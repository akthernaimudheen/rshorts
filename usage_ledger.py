"""First-party provider usage accounting over the existing rshorts wallet.

All mutators are server-only and participate in the caller's transaction.
execute_operation supplies durable transaction boundaries around network I/O.
No browser endpoint accepts prices, usage, provider receipts or wallet writes.
An operation is one dispatch attempt: uncertain requests are NEVER retried here.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re

from sqlalchemy import String, cast, select

import entitlements as wallet
from db import (CreditReservation, Job, JobStatus, ReservationStatus,
                TERMINAL_JOB_STATUSES, UsageOperation, UsageOperationEvent,
                utcnow)

TERMINAL = {"succeeded", "failed", "cancelled", "unknown"}
ERROR_CODES = {"provider_error", "provider_timeout", "provider_usage_unknown",
               "cancelled", "project_failed", "worker_lost", "invalid_result"}


def _quantity(value):
    if value is None:
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid usage") from exc
    if not number.is_finite() or not 0 <= number < Decimal("100000000000000"):
        raise ValueError("invalid usage")
    return number.quantize(Decimal("0.000001"))


def _money(value):
    if value is not None and (type(value) is not int or not 0 <= value <= 10**15):
        raise ValueError("cost must be nonnegative integer micro-units")
    return value


def _identifier(value, limit):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,%d}" % limit, value):
        raise ValueError("invalid accounting identifier")
    return value


def _journal(session, row, event, **detail):
    session.add(UsageOperationEvent(operation_id=row.id, event_type=event,
                                    detail=detail or None))


def _locked(session, user_id, operation_id):
    wallet._lock_user(session, user_id)
    row = session.execute(select(UsageOperation).where(
        UsageOperation.user_id == user_id,
        UsageOperation.operation_id == operation_id
    ).execution_options(populate_existing=True)).scalar_one_or_none()
    if row is None:
        raise ValueError("operation not found")
    return row


def track_generation(session, reservation):
    """Mirror base job holds, without introducing another charge or wallet."""
    row = session.execute(select(UsageOperation).where(
        UsageOperation.reservation_id == reservation.id)).scalar_one_or_none()
    if row is None:
        job = session.get(Job, reservation.job_id)
        row = UsageOperation(
            user_id=reservation.user_id, project_id=reservation.job_id,
            operation_id=f"generation:{reservation.job_id}",
            reservation_id=reservation.id, provider="rshorts",
            provider_model=job.kind.value, operation_type="generation",
            usage_unit="processing_seconds", credits_reserved=reservation.credits,
            status="reserved")
        session.add(row)
        session.flush()
        _journal(session, row, "reserved", credits=reservation.credits)
    elif row.credits_reserved != reservation.credits:
        row.credits_reserved = reservation.credits
        _journal(session, row, "resized", credits=reservation.credits)
    session.flush()
    return row


def reservation_settled(session, reservation, *, charge, quantity=None, unit=None):
    """Called inside the same transaction as every wallet settlement."""
    row = session.execute(select(UsageOperation).where(
        UsageOperation.reservation_id == reservation.id)).scalar_one_or_none()
    if row is None or row.completed_at is not None:
        return
    row.credits_consumed = charge or 0
    row.credits_refunded = row.credits_reserved - row.credits_consumed
    row.status = "succeeded" if charge is not None else (
        row.status if row.status in {"failed", "cancelled", "unknown"} else "failed")
    row.completed_at = utcnow()
    if row.operation_type == "generation" and quantity is not None:
        row.actual_usage = _quantity(quantity)
        row.credits_to_charge = charge or 0
    if row.operation_type == "generation" and charge is None:
        job = session.get(Job, row.project_id)
        if job and (job.status == JobStatus.cancelled or job.cancel_requested_at):
            row.status = "cancelled"
    _journal(session, row, "settled", status=row.status,
             consumed=row.credits_consumed, refunded=row.credits_refunded)


@dataclass(frozen=True)
class OperationQuote:
    user_id: str
    project_id: str
    operation_id: str
    provider: str
    provider_model: str
    operation_type: str
    usage_unit: str
    estimated_usage: Decimal | int | float
    credits: int
    estimated_cost_micros: int | None = None
    currency: str = "USD"


@dataclass(frozen=True)
class ProviderReceipt:
    actual_usage: Decimal | int | float | None
    provider_cost_micros: int | None
    credits_to_charge: int
    provider_request_id: str | None = None
    user_charge_micros: int | None = None


def reserve_operation(session, quote: OperationQuote):
    """Reserve a server-calculated maximum before dispatch; identical replay is
    harmless, a changed request under an existing key is a conflict.
    """
    for value, limit in ((quote.operation_id, 160), (quote.provider, 60),
                         (quote.provider_model, 120), (quote.operation_type, 60),
                         (quote.usage_unit, 30)):
        _identifier(value, limit)
    if quote.operation_type == "generation":
        raise ValueError("generation is reserved for the existing job ledger")
    if not re.fullmatch(r"[A-Z]{3}", quote.currency):
        raise ValueError("invalid currency")
    estimated = _quantity(quote.estimated_usage)
    if estimated is None:
        raise ValueError("estimated usage required")
    cost = _money(quote.estimated_cost_micros)
    if type(quote.credits) is not int or not 0 <= quote.credits <= 100_000:
        raise ValueError("invalid credit reservation")
    wallet._lock_user(session, quote.user_id)
    existing = session.execute(select(UsageOperation).where(
        UsageOperation.user_id == quote.user_id,
        UsageOperation.operation_id == quote.operation_id)).scalar_one_or_none()
    values = dict(project_id=quote.project_id, provider=quote.provider,
                  provider_model=quote.provider_model, operation_type=quote.operation_type,
                  usage_unit=quote.usage_unit, estimated_usage=estimated,
                  credits_reserved=quote.credits, estimated_cost_micros=cost,
                  currency=quote.currency)
    if existing:
        if any(getattr(existing, key) != value for key, value in values.items()):
            raise ValueError("operation idempotency conflict")
        return existing, False
    job = session.execute(select(Job).where(
        Job.id == quote.project_id, Job.user_id == quote.user_id
    ).execution_options(populate_existing=True)).scalar_one_or_none()
    if job is None or job.status in TERMINAL_JOB_STATUSES or job.cancel_requested_at:
        raise ValueError("project is not accepting operations")
    # Included-in-project provider usage still needs accounting, but must not
    # invent an extra customer charge or require an extra available credit.
    reservation = wallet.reserve(session, user_id=quote.user_id,
                                 job_id=None, credits=quote.credits) if quote.credits else None
    row = UsageOperation(user_id=quote.user_id, operation_id=quote.operation_id,
                         reservation_id=reservation.id if reservation else None,
                         status="reserved", **values)
    session.add(row)
    session.flush()
    _journal(session, row, "reserved", credits=quote.credits)
    return row, True


def start_operation(session, *, user_id, operation_id):
    """Only the first caller receives dispatch permission. COMMIT before I/O."""
    row = _locked(session, user_id, operation_id)
    from approval_beta import require_generation
    require_generation(session, user_id, row.project_id)
    if row.status != "reserved":
        return False
    job = session.get(Job, row.project_id)
    if job is None or job.status in TERMINAL_JOB_STATUSES or job.cancel_requested_at:
        fail_operation(session, user_id=user_id, operation_id=operation_id,
                       error_code="cancelled")
        return False
    row.status = "running"
    _journal(session, row, "dispatched")
    session.flush()
    return True


def record_result(session, *, user_id, operation_id, receipt: ProviderReceipt):
    usage = _quantity(receipt.actual_usage)
    cost = _money(receipt.provider_cost_micros)
    price = _money(receipt.user_charge_micros)
    if type(receipt.credits_to_charge) is not int or receipt.credits_to_charge < 0:
        raise ValueError("invalid customer charge")
    if receipt.provider_request_id is not None:
        _identifier(receipt.provider_request_id, 200)
    row = _locked(session, user_id, operation_id)
    # Replayed receipts never edit a settled bill. Preserve a late receipt
    # after cancellation/crash: provider spend can exist without user charges.
    if row.status in {"awaiting_project", "succeeded"}:
        return row
    if row.status == "reserved":
        raise ValueError("operation was not dispatched")
    if session.execute(select(UsageOperationEvent.id).where(
            UsageOperationEvent.operation_id == row.id,
            UsageOperationEvent.event_type == "provider_result")).first():
        return row
    row.actual_usage = usage
    row.provider_cost_micros = cost
    row.provider_request_id = receipt.provider_request_id
    # Estimate is a spending ceiling; an unexpectedly expensive response
    # never overdraws a wallet. Operator absorbs any overrun.
    row.credits_to_charge = min(receipt.credits_to_charge, row.credits_reserved)
    row.user_charge_micros = price if row.status not in TERMINAL else 0
    _journal(session, row, "provider_result", actual_usage=str(usage) if usage is not None else None,
             provider_cost_micros=cost, requested_credits=receipt.credits_to_charge)
    if row.status not in TERMINAL:
        row.status = "awaiting_project"
        session.flush()
        settle_project(session, user_id=user_id, project_id=row.project_id)
    session.flush()
    return row


def fail_operation(session, *, user_id, operation_id, error_code="provider_error",
                   actual_usage=None, provider_cost_micros=None, provider_request_id=None):
    row = _locked(session, user_id, operation_id)
    if row.status in TERMINAL:
        return row
    # Closed error vocabulary: raw provider errors may carry credentials.
    row.error_code = error_code if error_code in ERROR_CODES else "provider_error"
    row.status = ("unknown" if row.error_code in {"provider_timeout", "worker_lost"}
                  else "cancelled" if row.error_code == "cancelled" else "failed")
    if actual_usage is not None:
        row.actual_usage = _quantity(actual_usage)
    if provider_cost_micros is not None:
        row.provider_cost_micros = _money(provider_cost_micros)
    if provider_request_id is not None:
        row.provider_request_id = _identifier(provider_request_id, 200)
    row.user_charge_micros = 0
    session.flush()
    if row.reservation_id:
        wallet.release(session, reservation_id=row.reservation_id)
    else:
        row.completed_at = utcnow()
        _journal(session, row, "settled", status=row.status, consumed=0, refunded=0)
    return row


def settle_project(session, *, user_id, project_id, success=None):
    wallet._lock_user(session, user_id)
    job = session.execute(select(Job).where(
        Job.id == project_id, Job.user_id == user_id
    ).execution_options(populate_existing=True)).scalar_one_or_none()
    if success is None:
        if job and job.status not in TERMINAL_JOB_STATUSES:
            return
        success = bool(job and job.status == JobStatus.succeeded)
    # Never charge unfinished or failed output on caller assertion alone.
    success = success and bool(job and job.status == JobStatus.succeeded)
    rows = session.execute(select(UsageOperation).where(
        UsageOperation.user_id == user_id, UsageOperation.project_id == project_id,
        UsageOperation.operation_type != "generation",
        UsageOperation.status.in_(["reserved", "running", "awaiting_project"])
    ).execution_options(populate_existing=True)).scalars().all()
    for row in rows:
        if success and row.status == "awaiting_project":
            if row.reservation_id is None:
                row.status = "succeeded"
                row.completed_at = utcnow()
                _journal(session, row, "settled", status=row.status, consumed=0, refunded=0)
                continue
            wallet.commit(session, reservation_id=row.reservation_id,
                          credits_consumed=row.credits_to_charge,
                          kind=row.operation_type, quantity=float(row.actual_usage or 0),
                          unit=row.usage_unit, meta={"operationId": row.id})
        else:
            fail_operation(session, user_id=user_id, operation_id=row.operation_id,
                           error_code="worker_lost" if row.status == "running" else
                           "cancelled" if job and job.status == JobStatus.cancelled else "project_failed")


def reconcile(session, *, limit=200):
    """Bounded recovery for terminal jobs whose settlement was interrupted.

    Job.id is cast to text in the joins below. It is a uuid in Postgres while
    project_id is String(36) by design - a durable snapshot that outlives the
    job row - and Postgres refuses to compare the two. SQLite compares them
    happily, which is why this ran green in every test and failed on the first
    real production poll.
    """
    rows = session.execute(select(CreditReservation.user_id).outerjoin(
        UsageOperation, UsageOperation.reservation_id == CreditReservation.id
    ).outerjoin(Job, cast(Job.id, String(36)) == UsageOperation.project_id).where(
        CreditReservation.status == ReservationStatus.held,
        (Job.id.is_(None)) | Job.status.in_(TERMINAL_JOB_STATUSES)
    ).distinct().limit(limit)).scalars().all()
    for user_id in rows:
        wallet.release_stale_holds(session, user_id=user_id)
    pending = session.execute(select(UsageOperation.user_id, UsageOperation.project_id)
        .outerjoin(Job, cast(Job.id, String(36)) == UsageOperation.project_id).where(
            UsageOperation.reservation_id.is_(None),
            UsageOperation.status.in_(["reserved", "running", "awaiting_project"]),
            (Job.id.is_(None)) | Job.status.in_(TERMINAL_JOB_STATUSES)
        ).distinct().limit(limit)).all()
    for user_id, project_id in pending:
        settle_project(session, user_id=user_id, project_id=project_id)
    return len(rows)


class OperationAlreadyDispatched(Exception):
    """Use stored output or reconcile the provider receipt; do not send again."""


def execute_operation(session_factory, quote, request):
    """Provider-neutral execution boundary for the future TTS adapter.

    request() returns (application_result, ProviderReceipt). Never hold a DB
    lock during the request. A second caller cannot send the paid request again.
    A crash after dispatch requires reconciliation; no false exactly-once
    guarantee is made for a provider that lacks idempotency support.
    """
    with session_factory() as session:
        reserve_operation(session, quote)
        allowed = start_operation(session, user_id=quote.user_id, operation_id=quote.operation_id)
        session.commit()
    if not allowed:
        raise OperationAlreadyDispatched(quote.operation_id)
    try:
        result, receipt = request()
        with session_factory() as session:
            record_result(session, user_id=quote.user_id,
                          operation_id=quote.operation_id, receipt=receipt)
            session.commit()
        return result
    except Exception as exc:
        with session_factory() as session:
            fail_operation(session, user_id=quote.user_id, operation_id=quote.operation_id,
                           error_code="provider_timeout" if isinstance(exc, TimeoutError) else "provider_error")
            session.commit()
        raise


def history(session, *, user_id, limit=50, offset=0):
    rows = session.execute(select(UsageOperation).where(
        UsageOperation.user_id == user_id).order_by(
        UsageOperation.created_at.desc(), UsageOperation.id.desc()
    ).offset(offset).limit(limit)).scalars().all()
    return [{"id": row.id, "projectId": row.project_id,
             "operationType": row.operation_type, "provider": row.provider,
             "model": row.provider_model, "usageUnit": row.usage_unit,
             "estimatedUsage": str(row.estimated_usage) if row.estimated_usage is not None else None,
             "actualUsage": str(row.actual_usage) if row.actual_usage is not None else None,
             "creditsReserved": row.credits_reserved, "creditsConsumed": row.credits_consumed,
             "creditsRefunded": row.credits_refunded, "status": row.status,
             "createdAt": row.created_at.isoformat(),
             "completedAt": row.completed_at.isoformat() if row.completed_at else None}
            for row in rows]
