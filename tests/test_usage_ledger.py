"""Wallet/provider ledger invariants, including real competing DB sessions.

No provider network calls: execution tests use a counted fake paid operation.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import threading

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import db
import entitlements as wallet
import jobqueue
import usage_ledger as ledger


@pytest.fixture
def context(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'ledger.sqlite'}",
                           connect_args={"check_same_thread": False, "timeout": 15})
    db.Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    with maker() as session:
        user = db.User(email="one@example.test", email_normalised="one@example.test",
                       password_hash="test", status=db.UserStatus.active)
        other = db.User(email="two@example.test", email_normalised="two@example.test",
                        password_hash="test", status=db.UserStatus.active)
        session.add_all([user, other])
        session.flush()
        wallet.grant_credits(session, user_id=user.id, credits=20, reason="beta")
        job = db.Job(user_id=user.id, kind=db.JobKind.faceless, status=db.JobStatus.running)
        session.add(job)
        session.flush()
        wallet.reserve(session, user_id=user.id, job_id=job.id, credits=2)
        session.commit()
        quote = ledger.OperationQuote(user.id, job.id, "tts:beat-1:attempt-1",
                                      "mock_tts", "test-model", "tts", "characters",
                                      1000, 8, estimated_cost_micros=30000)
    yield maker, quote, other.id
    engine.dispose()


def _receipt(**overrides):
    return ledger.ProviderReceipt(**dict(actual_usage=750, provider_cost_micros=22500,
                                        credits_to_charge=6, **overrides))


def _run(maker, quote, receipt=None):
    return ledger.execute_operation(maker, quote, lambda: ("audio.wav", receipt or _receipt()))


def test_partial_refund_waits_for_successful_project(context):
    maker, quote, _ = context
    _run(maker, quote)
    with maker() as session:
        assert wallet.balance(session, quote.user_id) == 10
        row = session.scalar(select(db.UsageOperation).where(db.UsageOperation.operation_type == "tts"))
        assert row.status == "awaiting_project"
        assert row.actual_usage == Decimal(750)
        assert row.estimated_usage == Decimal(1000)
        assert row.provider_cost_micros == 22500
        assert row.credits_consumed == 0
        assert jobqueue.succeed(session, job_id=quote.project_id, quantity=12)
        session.refresh(row)
        assert (row.status, row.credits_consumed, row.credits_refunded) == ("succeeded", 6, 2)
        assert row.user_charge_micros is None  # free beta grant is not revenue
        assert wallet.balance(session, quote.user_id) == 12
        assert not jobqueue.succeed(session, job_id=quote.project_id)
        assert len(session.scalars(select(db.UsageEvent)).all()) == 2


@pytest.mark.parametrize("cancel", [False, True])
def test_successful_provider_but_failed_video_costs_user_nothing(context, cancel):
    maker, quote, _ = context
    _run(maker, quote)
    with maker() as session:
        if cancel:
            jobqueue.mark_cancelled(session, job_id=quote.project_id)
        else:
            jobqueue.fail(session, job_id=quote.project_id, retryable=False)
        row = session.scalar(select(db.UsageOperation).where(db.UsageOperation.operation_type == "tts"))
        assert row.provider_cost_micros == 22500  # platform still paid
        assert row.credits_consumed == 0 and row.credits_refunded == 8
        assert row.user_charge_micros == 0
        assert wallet.balance(session, quote.user_id) == 20


def test_idempotency_replay_does_not_dispatch_again(context):
    maker, quote, _ = context
    calls = []
    request = lambda: (calls.append(1), _receipt())
    ledger.execute_operation(maker, quote, request)
    with pytest.raises(ledger.OperationAlreadyDispatched):
        ledger.execute_operation(maker, quote, request)
    assert calls == [1]
    with maker() as session:
        with pytest.raises(ValueError, match="idempotency conflict"):
            ledger.reserve_operation(session, replace(quote, estimated_usage=999))


def test_insufficient_credits_prevents_provider_call(context):
    maker, quote, _ = context
    with pytest.raises(wallet.InsufficientCredits):
        ledger.execute_operation(maker, replace(quote, credits=19),
                                 lambda: pytest.fail("must not spend provider quota"))
    with maker() as session:
        assert wallet.balance(session, quote.user_id) == 18
        assert len(ledger.history(session, user_id=quote.user_id)) == 1


@pytest.mark.parametrize("exception,status", [(RuntimeError, "failed"), (TimeoutError, "unknown")])
def test_provider_errors_release_hold_without_recording_secrets(context, exception, status):
    maker, quote, _ = context
    def request():
        raise exception("Authorization: Bearer sensitive-placeholder")
    with pytest.raises(exception):
        ledger.execute_operation(maker, quote, request)
    with maker() as session:
        row = session.scalar(select(db.UsageOperation).where(db.UsageOperation.operation_type == "tts"))
        assert row.status == status and row.provider_cost_micros is None
        assert row.credits_refunded == 8 and wallet.balance(session, quote.user_id) == 18
        assert "sensitive-placeholder" not in str(ledger.history(session, user_id=quote.user_id))
        assert "sensitive-placeholder" not in str([e.detail for e in session.scalars(select(db.UsageOperationEvent))])
    with pytest.raises(ledger.OperationAlreadyDispatched):
        _run(maker, quote)


def test_unknown_provider_usage_is_not_fabricated_from_estimate(context):
    maker, quote, _ = context
    _run(maker, quote, ledger.ProviderReceipt(None, None, 4))
    with maker() as session:
        jobqueue.succeed(session, job_id=quote.project_id)
        row = session.scalar(select(db.UsageOperation).where(db.UsageOperation.operation_type == "tts"))
        assert row.actual_usage is None and row.provider_cost_micros is None
        assert row.estimated_usage == 1000


def test_overrun_is_recorded_but_never_overdraws_wallet(context):
    maker, quote, _ = context
    _run(maker, quote, ledger.ProviderReceipt(10000, 300000, 100))
    with maker() as session:
        jobqueue.succeed(session, job_id=quote.project_id)
        row = session.scalar(select(db.UsageOperation).where(db.UsageOperation.operation_type == "tts"))
        assert row.actual_usage == 10000 and row.provider_cost_micros == 300000
        assert row.credits_consumed == 8 and row.credits_refunded == 0
        assert wallet.balance(session, quote.user_id) == 10


def test_operations_and_projects_are_owner_scoped(context):
    maker, quote, other = context
    _run(maker, quote)
    with maker() as session:
        assert ledger.history(session, user_id=other) == []
        with pytest.raises(ValueError, match="operation not found"):
            ledger.fail_operation(session, user_id=other, operation_id=quote.operation_id)
        with pytest.raises(ValueError, match="project"):
            ledger.reserve_operation(session, replace(quote, user_id=other))
        with pytest.raises(ValueError, match="project not found"):
            wallet.reserve(session, user_id=other, job_id=quote.project_id, credits=1)


def test_crash_after_dispatch_is_not_retried_and_releases_on_terminal_recovery(context):
    maker, quote, _ = context
    with maker() as session:
        ledger.reserve_operation(session, quote)
        assert ledger.start_operation(session, user_id=quote.user_id, operation_id=quote.operation_id)
        session.commit()  # worker dies here, provider outcome unknown
    with pytest.raises(ledger.OperationAlreadyDispatched):
        _run(maker, quote)
    with maker() as session:
        job = session.get(db.Job, quote.project_id)
        job.status = db.JobStatus.failed
        session.commit()  # simulate legacy crash between terminal state and credits
    with maker() as session:
        ledger.reconcile(session)
        session.commit()
        assert wallet.balance(session, quote.user_id) == 20
        rows = ledger.history(session, user_id=quote.user_id)
        assert next(r for r in rows if r["operationType"] == "tts")["status"] == "unknown"
        ledger.reconcile(session)
        assert wallet.balance(session, quote.user_id) == 20


def test_late_provider_receipt_preserves_cost_without_charging_cancelled_project(context):
    maker, quote, _ = context
    with maker() as session:
        ledger.reserve_operation(session, quote)
        ledger.start_operation(session, user_id=quote.user_id, operation_id=quote.operation_id)
        jobqueue.mark_cancelled(session, job_id=quote.project_id)
    with maker() as session:
        row = ledger.record_result(session, user_id=quote.user_id,
                                   operation_id=quote.operation_id, receipt=_receipt())
        session.commit()
        assert row.provider_cost_micros == 22500 and row.actual_usage == 750
        assert row.credits_consumed == 0 and row.credits_refunded == 8
        assert row.user_charge_micros == 0
        assert wallet.balance(session, quote.user_id) == 20


def test_stale_worker_exhaustion_refunds_all_holds(context):
    maker, quote, _ = context
    _run(maker, quote)
    with maker() as session:
        job = session.get(db.Job, quote.project_id)
        job.attempt_count = job.max_attempts
        job.heartbeat_at = db.utcnow() - timedelta(hours=2)
        session.commit()
        assert jobqueue.reconcile_stale(session)["failed"] == 1
        assert wallet.balance(session, quote.user_id) == 20


def test_cancellation_racing_with_success_cannot_charge(context):
    maker, quote, _ = context
    _run(maker, quote)
    with maker() as stale, maker() as current:
        stale.get(db.Job, quote.project_id)
        jobqueue.request_cancel(current, job_id=quote.project_id, user_id=quote.user_id)
        assert not jobqueue.succeed(stale, job_id=quote.project_id)
        assert wallet.balance(stale, quote.user_id) == 20


def test_two_independent_sessions_cannot_overspend(context):
    maker, quote, _ = context
    barrier = threading.Barrier(2)
    def reserve(i):
        with maker() as session:
            barrier.wait()
            try:
                ledger.reserve_operation(session, replace(quote, operation_id=f"tts:{i}", credits=12))
                session.commit()
                return True
            except wallet.InsufficientCredits:
                session.rollback()
                return False
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(reserve, range(2)))
    assert sorted(results) == [False, True]
    with maker() as session:
        assert wallet.balance(session, quote.user_id) == 6


def test_competing_provider_dispatch_sends_once(context):
    maker, quote, _ = context
    barrier = threading.Barrier(2)
    calls = []
    def execute(_):
        barrier.wait()
        try:
            ledger.execute_operation(maker, quote, lambda: (calls.append(1), _receipt()))
        except ledger.OperationAlreadyDispatched:
            pass
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(execute, range(2)))
    assert calls == [1]


def test_stale_sessions_cannot_double_settle_reservation(context):
    maker, quote, _ = context
    with maker() as session:
        reservation_id = session.scalar(select(db.CreditReservation.id).where(
            db.CreditReservation.job_id == quote.project_id))
    barrier = threading.Barrier(2)
    def commit(_):
        with maker() as session:
            reservation = session.get(db.CreditReservation, reservation_id)
            assert reservation.status == db.ReservationStatus.held
            barrier.wait()
            wallet.commit(session, reservation_id=reservation.id)
            session.commit()
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(commit, range(2)))
    with maker() as session:
        assert len(session.scalars(select(db.UsageEvent)).all()) == 1
        assert wallet.balance(session, quote.user_id) == 18


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), "bad"])
def test_invalid_usage_never_reserves(context, value):
    maker, quote, _ = context
    with maker() as session:
        with pytest.raises(ValueError):
            ledger.reserve_operation(session, replace(quote, estimated_usage=value))
        assert wallet.balance(session, quote.user_id) == 18


@pytest.mark.parametrize("value", [-1, 0.01, True, 10**16])
def test_money_must_be_integer_micro_units(context, value):
    maker, quote, _ = context
    with maker() as session:
        with pytest.raises(ValueError):
            ledger.reserve_operation(session, replace(quote, estimated_cost_micros=value))


def test_transaction_rollback_undoes_operation_and_hold(context):
    maker, quote, _ = context
    with maker() as session:
        ledger.reserve_operation(session, quote)
        session.rollback()
    with maker() as session:
        assert wallet.balance(session, quote.user_id) == 18
        assert len(ledger.history(session, user_id=quote.user_id)) == 1


def test_live_project_provider_hold_survives_credit_reset(context):
    maker, quote, _ = context
    _run(maker, quote)
    with maker() as session:
        assert wallet.release_stale_holds(session, user_id=quote.user_id) == 0
        assert wallet.balance(session, quote.user_id) == 10


def test_zero_credit_consumption_refunds_whole_estimate(context):
    maker, quote, _ = context
    _run(maker, quote, ledger.ProviderReceipt(0, 0, 0))
    with maker() as session:
        jobqueue.succeed(session, job_id=quote.project_id)
        row = session.scalar(select(db.UsageOperation).where(db.UsageOperation.operation_type == "tts"))
        assert (row.credits_consumed, row.credits_refunded) == (0, 8)
        assert row.provider_cost_micros == 0


def test_grant_key_cannot_be_reused_for_a_different_account(context):
    maker, quote, other = context
    with maker() as session:
        wallet.grant_credits(session, user_id=quote.user_id, credits=1,
                             reason="test", external_ref="grant-1")
        session.commit()
    with maker() as session:
        with pytest.raises(ValueError, match="idempotency conflict"):
            wallet.grant_credits(session, user_id=other, credits=1,
                                 reason="test", external_ref="grant-1")
