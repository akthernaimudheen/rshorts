"""Credit ledger correctness.

FIRST-PARTY TEST. The property that matters commercially: a job that fails
must not permanently consume a customer's credits, and no replay of any
settlement step may double-charge or double-refund.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import db
import entitlements as ent


@pytest.fixture()
def session(tmp_path):
    """Isolated SQLite database per test — no shared state between cases."""
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'t.sqlite3'}",
                           future=True,
                           connect_args={"check_same_thread": False})
    db.Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False, future=True)()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture()
def user(session):
    u = db.User(email="a@example.test", email_normalised="a@example.test",
                password_hash="x", status=db.UserStatus.active)
    session.add(u)
    session.flush()
    return u


def _job(session, user, jid="job-1"):
    j = db.Job(id=jid, user_id=user.id, status=db.JobStatus.queued)
    session.add(j)
    session.flush()
    return j


# --------------------------------------------------------------------------- #
# balance arithmetic
# --------------------------------------------------------------------------- #

def test_new_account_has_no_credits(session, user):
    assert ent.balance(session, user.id) == 0


def test_grant_increases_balance(session, user):
    ent.grant_credits(session, user_id=user.id, credits=10, reason="beta")
    assert ent.balance(session, user.id) == 10


def test_hold_reduces_available_balance_immediately(session, user):
    """A user must not be able to queue work they cannot pay for just because
    the first job has not finished yet."""
    ent.grant_credits(session, user_id=user.id, credits=10, reason="beta")
    j = _job(session, user)
    ent.reserve(session, user_id=user.id, job_id=j.id, credits=4)
    assert ent.balance(session, user.id) == 6


def test_revoked_grant_stops_counting(session, user):
    g = ent.grant_credits(session, user_id=user.id, credits=10, reason="beta")
    g.revoked_at = db.utcnow()
    session.flush()
    assert ent.balance(session, user.id) == 0


# --------------------------------------------------------------------------- #
# the commercial guarantee
# --------------------------------------------------------------------------- #

def test_failed_job_does_not_consume_credits(session, user):
    ent.grant_credits(session, user_id=user.id, credits=10, reason="beta")
    j = _job(session, user)
    ent.reserve(session, user_id=user.id, job_id=j.id, credits=6)
    assert ent.balance(session, user.id) == 4      # held

    ent.release_for_job(session, job_id=j.id)      # job failed

    assert ent.balance(session, user.id) == 10, \
        "a failed job must return the customer's credits in full"


def test_successful_job_consumes_exactly_the_reservation(session, user):
    ent.grant_credits(session, user_id=user.id, credits=10, reason="beta")
    j = _job(session, user)
    ent.reserve(session, user_id=user.id, job_id=j.id, credits=6)
    ent.commit_for_job(session, job_id=j.id, quantity=310.0)
    assert ent.balance(session, user.id) == 4

    events = session.query(db.UsageEvent).all()
    assert len(events) == 1
    assert events[0].credits == 6
    assert events[0].quantity == 310.0


def test_cannot_reserve_more_than_balance(session, user):
    ent.grant_credits(session, user_id=user.id, credits=3, reason="beta")
    j = _job(session, user)
    with pytest.raises(ent.InsufficientCredits) as exc:
        ent.reserve(session, user_id=user.id, job_id=j.id, credits=5)
    assert exc.value.required == 5 and exc.value.available == 3
    assert ent.balance(session, user.id) == 3, "a refused reservation holds nothing"


# --------------------------------------------------------------------------- #
# replay safety
# --------------------------------------------------------------------------- #

def test_reserving_twice_for_one_job_holds_once(session, user):
    ent.grant_credits(session, user_id=user.id, credits=10, reason="beta")
    j = _job(session, user)
    a = ent.reserve(session, user_id=user.id, job_id=j.id, credits=4)
    b = ent.reserve(session, user_id=user.id, job_id=j.id, credits=4)
    assert a.id == b.id
    assert ent.balance(session, user.id) == 6, "double-submit must not double-hold"


def test_remote_source_hold_resizes_once_duration_is_known(session, user):
    ent.grant_credits(session, user_id=user.id, credits=10, reason="beta")
    j = _job(session, user)
    ent.reserve(session, user_id=user.id, job_id=j.id, credits=1)

    ent.resize_held_reservation_for_job(session, job_id=j.id, credits=7)
    ent.resize_held_reservation_for_job(session, job_id=j.id, credits=7)

    assert ent.balance(session, user.id) == 3


def test_remote_source_hold_cannot_exceed_available_balance(session, user):
    ent.grant_credits(session, user_id=user.id, credits=5, reason="beta")
    j = _job(session, user)
    ent.reserve(session, user_id=user.id, job_id=j.id, credits=1)

    with pytest.raises(ent.InsufficientCredits) as exc:
        ent.resize_held_reservation_for_job(session, job_id=j.id, credits=6)

    assert exc.value.required == 6 and exc.value.available == 5
    assert ent.balance(session, user.id) == 4


def test_commit_is_idempotent(session, user):
    ent.grant_credits(session, user_id=user.id, credits=10, reason="beta")
    j = _job(session, user)
    ent.reserve(session, user_id=user.id, job_id=j.id, credits=4)
    ent.commit_for_job(session, job_id=j.id)
    ent.commit_for_job(session, job_id=j.id)          # replayed delivery
    assert session.query(db.UsageEvent).count() == 1
    assert ent.balance(session, user.id) == 6


def test_release_after_commit_does_not_refund(session, user):
    """Late failure signal on an already-settled job must not hand back
    credits that were legitimately consumed."""
    ent.grant_credits(session, user_id=user.id, credits=10, reason="beta")
    j = _job(session, user)
    ent.reserve(session, user_id=user.id, job_id=j.id, credits=4)
    ent.commit_for_job(session, job_id=j.id)
    assert ent.release_for_job(session, job_id=j.id) is False
    assert ent.balance(session, user.id) == 6


def test_release_is_idempotent(session, user):
    ent.grant_credits(session, user_id=user.id, credits=10, reason="beta")
    j = _job(session, user)
    ent.reserve(session, user_id=user.id, job_id=j.id, credits=4)
    assert ent.release_for_job(session, job_id=j.id) is True
    assert ent.release_for_job(session, job_id=j.id) is False
    assert ent.balance(session, user.id) == 10


def test_grant_external_ref_is_idempotent(session, user):
    """Shape check for future Stripe webhooks: a replayed delivery must not
    grant credits twice."""
    a = ent.grant_credits(session, user_id=user.id, credits=50,
                          reason="stripe", external_ref="evt_123")
    b = ent.grant_credits(session, user_id=user.id, credits=50,
                          reason="stripe", external_ref="evt_123")
    assert a.id == b.id
    assert ent.balance(session, user.id) == 50


# --------------------------------------------------------------------------- #
# pricing + limits
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("seconds,expected", [
    (None, 1), (0, 1), (1, 1), (59, 1), (60, 1), (61, 2), (600, 10), (601, 11),
])
def test_credits_round_up_per_started_minute(seconds, expected):
    assert ent.credits_for_duration(seconds) == expected


def test_concurrent_job_limit_enforced(session, user):
    user.max_concurrent_jobs = 1
    session.flush()
    _job(session, user, "j1")
    with pytest.raises(ent.LimitExceeded):
        ent.check_concurrent_jobs(session, user.id)


def test_terminal_jobs_do_not_count_against_concurrency(session, user):
    user.max_concurrent_jobs = 1
    j = _job(session, user, "j1")
    j.status = db.JobStatus.succeeded
    session.flush()
    ent.check_concurrent_jobs(session, user.id)     # must not raise


@pytest.mark.parametrize("status", list(db.JobStatus))
def test_displayed_active_jobs_match_admission_for_every_status(session, user, status):
    user.max_concurrent_jobs = 1
    job = _job(session, user)
    job.status = status
    job.kind = db.JobKind.faceless
    session.flush()
    summary = ent.summary(session, user.id)
    active = status in (db.JobStatus.queued, db.JobStatus.claimed, db.JobStatus.running)
    assert summary["activeJobCount"] == int(active)
    assert [j["id"] for j in summary["activeJobs"]] == ([job.id] if active else [])
    assert summary["creditsHeld"] == 0
    if active:
        with pytest.raises(ent.LimitExceeded):
            ent.check_concurrent_jobs(session, user.id)
    else:
        ent.check_concurrent_jobs(session, user.id)


def test_summary_counts_all_slots_and_only_owners_jobs(session, user):
    other = db.User(email="other@example.test", email_normalised="other@example.test",
                    password_hash="x", status=db.UserStatus.active)
    session.add(other)
    session.flush()
    _job(session, other, "other-job")
    for i in range(7):
        _job(session, user, f"active-{i}")
    summary = ent.summary(session, user.id)
    assert summary["activeJobCount"] == 7
    assert len(summary["activeJobs"]) == 5
    assert all(j["id"] != "other-job" for j in summary["activeJobs"])


def test_review_wait_occupies_slot_until_cancelled(session, user):
    user.max_concurrent_jobs = 1
    job = _job(session, user)
    job.stage = "awaiting_review"
    session.flush()
    assert ent.summary(session, user.id)["activeJobCount"] == 1
    with pytest.raises(ent.LimitExceeded):
        ent.check_concurrent_jobs(session, user.id)
    job.status = db.JobStatus.cancelled
    session.flush()
    assert ent.summary(session, user.id)["activeJobCount"] == 0
    ent.check_concurrent_jobs(session, user.id)


def test_storage_limit_enforced(session, user):
    user.max_storage_bytes = 1000
    session.add(db.Asset(user_id=user.id, kind=db.AssetKind.upload,
                         storage_key="k1", display_name="a.mp4",
                         content_type="video/mp4", size_bytes=900))
    session.flush()
    with pytest.raises(ent.LimitExceeded):
        ent.check_storage(session, user.id, incoming_bytes=200)


def test_summary_never_advertises_active_billing(session, user):
    assert ent.summary(session, user.id)["billingActive"] is False
@pytest.mark.parametrize("status,expected_released,expected_used", [
    (db.JobStatus.failed, 1, 0),
    (db.JobStatus.cancelled, 1, 0),
    (db.JobStatus.succeeded, 0, 4),
    (db.JobStatus.queued, 0, 0),
    (db.JobStatus.running, 0, 0),
])
def test_reset_settles_only_finished_jobs(session, user, status, expected_released, expected_used):
    ent.grant_credits(session, user_id=user.id, credits=10, reason="test")
    job = _job(session, user)
    ent.reserve(session, user_id=user.id, job_id=job.id, credits=4)
    job.status = status
    session.flush()
    result = ent.reset_account(session, user_id=user.id, target_credits=20, reason="test")
    session.commit()
    assert result["released"] == expected_released
    assert result["balance"] == 20
    assert ent.summary(session, user.id)["creditsUsed"] == expected_used
    if status in (db.JobStatus.running, db.JobStatus.queued):
        assert ent.summary(session, user.id)["creditsHeld"] == 4
        assert job.status == status
    replay = ent.reset_account(session, user_id=user.id, target_credits=20, reason="test")
    assert replay["granted"] == 0 and replay["released"] == 0


def test_reset_does_not_reduce_existing_balance(session, user):
    ent.grant_credits(session, user_id=user.id, credits=395, reason="test")
    result = ent.reset_account(session, user_id=user.id, target_credits=200, reason="test")
    assert result == {"granted": 0, "released": 0, "balance": 395}


def test_reset_refuses_unknown_account(session):
    with pytest.raises(ValueError, match="account not found"):
        ent.reset_account(session, user_id="missing", target_credits=200, reason="test")
