"""entitlements.py — credits, limits and usage.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

THE MODEL
---------
Balance is *derived*, never stored:

    balance = sum(active grants)
            - sum(credits committed as usage)
            - sum(credits currently held in reservations)

A stored counter is the wrong shape for money-adjacent state: it cannot be
audited, and every crash between "decrement" and "do the work" silently steals
from the customer. Deriving it means the ledger rows *are* the truth and a
disagreement is impossible rather than merely unlikely.

The lifecycle a job drives:

    reserve()  -> a `held` CreditReservation, balance drops immediately so a
                  user cannot queue ten jobs they can only afford one of
    commit()   -> reservation becomes `committed` and a UsageEvent is written
    release()  -> reservation becomes `released`, balance returns in full

Because a job carries at most one reservation (unique constraint on job_id),
reserve/commit/release are all idempotent: replaying any of them is a no-op
rather than a double charge or a double refund.

Payments are NOT active in the beta. Credits are admin-granted. The Stripe
shapes exist in db.py so this module can later gain a webhook-driven grant
path without a migration of live data.
"""

import os
from datetime import datetime, timezone

from sqlalchemy import func, select, update

from db import (CreditGrant, CreditReservation, Job, JobStatus,
                ReservationStatus, UsageEvent, User, utcnow)


class InsufficientCredits(Exception):
    """Raised instead of returning a falsy value so a caller cannot forget to
    check and start work that was never paid for."""

    def __init__(self, required: int, available: int):
        self.required = required
        self.available = available
        super().__init__(f"needs {required} credits, has {available}")


class LimitExceeded(Exception):
    def __init__(self, limit_name: str, limit: int, current: int):
        self.limit_name = limit_name
        self.limit = limit
        self.current = current
        super().__init__(f"{limit_name} limit reached ({current}/{limit})")


# --------------------------------------------------------------------------- #
# plan defaults (beta: one plan, admin-granted credits)
# --------------------------------------------------------------------------- #

BETA_PLAN = {
    "code": "beta",
    "name": "Beta",
    "max_concurrent_jobs": int(os.environ.get("BETA_MAX_CONCURRENT_JOBS", "1")),
    "max_storage_bytes": int(os.environ.get(
        "BETA_MAX_STORAGE_BYTES", str(5 * 1024 ** 3))),        # 5 GiB
    "max_upload_bytes": int(os.environ.get(
        "BETA_MAX_UPLOAD_BYTES", str(2 * 1024 ** 3))),         # 2 GiB
    "max_source_seconds": int(os.environ.get(
        "BETA_MAX_SOURCE_SECONDS", str(60 * 60))),             # 60 min
    "retention_hours": int(os.environ.get("BETA_RETENTION_HOURS", "24")),
}

# One credit per started minute of source media, floor 1. Deliberately simple
# and explained in the UI; a per-clip price would punish a user whose video
# yields fewer good moments than they hoped.
CREDITS_PER_MINUTE = int(os.environ.get("CREDITS_PER_MINUTE", "1"))


def credits_for_duration(duration_seconds: float | None) -> int:
    if not duration_seconds or duration_seconds <= 0:
        return CREDITS_PER_MINUTE
    minutes = int(duration_seconds // 60)
    if duration_seconds % 60:
        minutes += 1
    return max(1, minutes) * CREDITS_PER_MINUTE


# --------------------------------------------------------------------------- #
# balance
# --------------------------------------------------------------------------- #

def _granted(session, user_id: str, now: datetime) -> int:
    stmt = select(func.coalesce(func.sum(CreditGrant.credits), 0)).where(
        CreditGrant.user_id == user_id,
        CreditGrant.revoked_at.is_(None),
        (CreditGrant.expires_at.is_(None)) | (CreditGrant.expires_at > now),
    )
    return int(session.execute(stmt).scalar_one() or 0)


def _committed(session, user_id: str) -> int:
    stmt = select(func.coalesce(func.sum(UsageEvent.credits), 0)).where(
        UsageEvent.user_id == user_id)
    return int(session.execute(stmt).scalar_one() or 0)


def _held(session, user_id: str) -> int:
    stmt = select(func.coalesce(func.sum(CreditReservation.credits), 0)).where(
        CreditReservation.user_id == user_id,
        CreditReservation.status == ReservationStatus.held,
    )
    return int(session.execute(stmt).scalar_one() or 0)


def balance(session, user_id: str) -> int:
    now = utcnow()
    return max(0, _granted(session, user_id, now) - _committed(session, user_id)
               - _held(session, user_id))


def active_jobs_query(user_id: str):
    """The jobs occupying slots, shared by admission checks and the UI."""
    return select(Job).where(
        Job.user_id == user_id,
        Job.status.in_((JobStatus.queued, JobStatus.claimed, JobStatus.running)),
    )


def active_job_count(session, user_id: str) -> int:
    return int(session.scalar(
        active_jobs_query(user_id).with_only_columns(func.count(Job.id))) or 0)


def summary(session, user_id: str) -> dict:
    """What the UI shows. No checkout affordances in the beta — the caller must
    not render a purchase button off the back of this."""
    now = utcnow()
    granted = _granted(session, user_id, now)
    committed = _committed(session, user_id)
    held = _held(session, user_id)
    user = session.get(User, user_id)
    return {
        "plan": BETA_PLAN["code"],
        "planName": BETA_PLAN["name"],
        "creditsGranted": granted,
        "creditsUsed": committed,
        "creditsHeld": held,
        "creditsRemaining": max(0, granted - committed - held),
        "maxConcurrentJobs": (user.max_concurrent_jobs
                              if user and user.max_concurrent_jobs is not None
                              else BETA_PLAN["max_concurrent_jobs"]),
        "maxStorageBytes": (user.max_storage_bytes
                            if user and user.max_storage_bytes is not None
                            else BETA_PLAN["max_storage_bytes"]),
        "maxUploadBytes": BETA_PLAN["max_upload_bytes"],
        "maxSourceSeconds": BETA_PLAN["max_source_seconds"],
        "retentionHours": BETA_PLAN["retention_hours"],
        # Explicitly stated so the UI cannot imply payments are live.
        "billingActive": False,
        "activeJobCount": active_job_count(session, user_id),
        "activeJobs": [{"id": j.id, "kind": j.kind.value, "status": j.status.value,
                        "stage": j.stage, "progress": j.progress}
                       for j in session.scalars(active_jobs_query(user_id)
                                                .order_by(Job.created_at).limit(5))],
    }


# --------------------------------------------------------------------------- #
# grants
# --------------------------------------------------------------------------- #

def release_stale_holds(session, *, user_id: str) -> int:
    """Release reservations whose job is finished or gone.

    Active jobs keep their reservations. Successful jobs are charged, not
    refunded. Concurrency limits count active jobs, not credit holds; this
    operation does not cancel queued work or replace a running worker."""
    from db import Job, TERMINAL_JOB_STATUSES, UsageOperation

    _lock_user(session, user_id)

    released = 0
    rows = session.execute(
        select(CreditReservation).where(
            CreditReservation.user_id == user_id,
            CreditReservation.status == ReservationStatus.held)
    ).scalars().all()

    for row in rows:
        operation = session.execute(select(UsageOperation).where(
            UsageOperation.reservation_id == row.id)).scalar_one_or_none()
        project_id = row.job_id or (operation.project_id if operation else None)
        job = session.get(Job, project_id) if project_id else None
        if operation and operation.operation_type != "generation":
            from usage_ledger import settle_project
            if job is None or job.status in TERMINAL_JOB_STATUSES:
                settle_project(session, user_id=user_id, project_id=project_id)
                session.refresh(row)
                released += int(row.status == ReservationStatus.released)
            continue
        if job is not None and job.status == JobStatus.succeeded:
            commit_for_job(session, job_id=job.id)
        elif job is None or job.status in TERMINAL_JOB_STATUSES:
            released += int(release(session, reservation_id=row.id))
    return released


def reset_account(session, *, user_id: str, target_credits: int,
                  reason: str, granted_by: str | None = None) -> dict:
    """Bring an account's usable balance to `target_credits`.

    Written for private-beta testing, where an account runs dry mid-session and
    the operator wants it usable again in one action.

    Two things happen, because either alone leaves the account stuck:
      * stale holds are released - a hold from a job that will never finish
        blocks new submissions regardless of balance;
      * a grant tops the balance up to the target.

    It only ever grants. Deliberately: revoking already-consumed credits would
    rewrite usage history, and usage is what a future invoice is built from.
    An account already above the target is left alone rather than reduced.
    """
    if target_credits < 0 or target_credits > 100_000:
        raise ValueError("invalid credit target")
    # Acquire SQLite's write lock before reading the ledger so concurrent
    # resets cannot both calculate and grant the same shortfall.
    if session.bind.dialect.name == "sqlite":
        from sqlalchemy import update
        session.execute(update(User).where(User.id == user_id).values(id=User.id))
    else:
        _lock_user(session, user_id)
    if session.get(User, user_id) is None:
        raise ValueError("account not found")
    released = release_stale_holds(session, user_id=user_id)
    session.flush()
    current = balance(session, user_id)

    granted = 0
    if current < target_credits:
        granted = target_credits - current
        grant_credits(session, user_id=user_id, credits=granted,
                      reason=reason, granted_by=granted_by)

    return {"released": released, "granted": granted,
            "balance": balance(session, user_id)}


def grant_credits(session, *, user_id: str, credits: int, reason: str,
                  granted_by: str | None = None, expires_at=None,
                  external_ref: str | None = None) -> CreditGrant:
    """Admin-granted beta credits. `external_ref` is the idempotency handle for
    a future Stripe-driven grant: the unique constraint makes a replayed
    webhook a no-op instead of free money."""
    if type(credits) is not int or credits <= 0:
        raise ValueError("grant must be positive")

    _lock_user(session, user_id)

    if external_ref:
        existing = session.execute(
            select(CreditGrant).where(CreditGrant.external_ref == external_ref)
        ).scalar_one_or_none()
        if existing:
            if existing.user_id != user_id or existing.credits != credits:
                raise ValueError("grant idempotency conflict")
            return existing

    grant = CreditGrant(user_id=user_id, credits=credits, reason=reason,
                        granted_by=granted_by, expires_at=expires_at,
                        external_ref=external_ref)
    session.add(grant)
    session.flush()
    return grant


# --------------------------------------------------------------------------- #
# daily free credits (launch free tier)
# --------------------------------------------------------------------------- #

# 0 disables the free tier entirely; the launch default is set in .env.
DAILY_CREDITS = int(os.environ.get("LAUNCH_DAILY_CREDITS", "0"))


def ensure_daily_credits(session, user_id: str) -> None:
    """Top an account up to today's free allowance, once per UTC day.

    The free tier is "up to LAUNCH_DAILY_CREDITS credits every day", not
    "+LAUNCH_DAILY_CREDITS every day": an account already holding at least the
    allowance gets nothing, so free credits cannot be banked into an unlimited
    balance. The external_ref makes the same day's grant idempotent even if
    two requests race — grant_credits enforces the unique ref.
    """
    if DAILY_CREDITS <= 0:
        return
    ref = f"daily:{user_id}:{utcnow().strftime('%Y%m%d')}"
    already = session.execute(select(CreditGrant.id).where(
        CreditGrant.external_ref == ref)).scalar_one_or_none()
    if already is not None:
        return
    current = balance(session, user_id)
    if current >= DAILY_CREDITS:
        return
    grant_credits(session, user_id=user_id, credits=DAILY_CREDITS - current,
                  reason="Daily free credits", external_ref=ref)
    session.flush()


# --------------------------------------------------------------------------- #
# reserve / commit / release
# --------------------------------------------------------------------------- #

def _lock_user(session, user_id: str):
    """Serialise concurrent reservations for one account.

    Take the write lock BEFORE reading balance or settlement state. A SQLite
    no-op UPDATE is necessary: single-writer does not serialize earlier reads.
    The caller owns commit/rollback; these helpers never commit half a job.
    """
    if session.bind.dialect.name == "postgresql":
        found = session.execute(
            select(User.id).where(User.id == user_id).with_for_update()).scalar_one_or_none()
    else:
        found = session.execute(update(User).where(User.id == user_id)
                                .values(id=User.id)).rowcount
    if not found:
        raise ValueError("account not found")


def reserve(session, *, user_id: str, job_id: str | None, credits: int
            ) -> CreditReservation:
    """Hold credits. Raises InsufficientCredits rather than returning None."""
    if type(credits) is not int or credits <= 0:
        raise ValueError("reservation must be positive")

    _lock_user(session, user_id)
    from approval_beta import require_generation
    require_generation(session, user_id)
    # The launch free tier: every approved account holds up to today's
    # allowance before the balance check, so a fresh signup can always work.
    if DAILY_CREDITS > 0:
        ensure_daily_credits(session, user_id)
    if job_id and session.execute(select(Job.id).where(
            Job.id == job_id, Job.user_id == user_id)).scalar_one_or_none() is None:
        raise ValueError("project not found")

    # Idempotent: a job already holding a reservation gets the same one back.
    if job_id:
        existing = session.execute(
            select(CreditReservation).where(CreditReservation.job_id == job_id)
        ).scalar_one_or_none()
        if existing:
            if existing.user_id != user_id:
                raise ValueError("reservation owner mismatch")
            return existing

    available = balance(session, user_id)
    if available < credits:
        raise InsufficientCredits(credits, available)

    reservation = CreditReservation(
        user_id=user_id, job_id=job_id, credits=credits,
        status=ReservationStatus.held)
    session.add(reservation)
    session.flush()
    if job_id:
        from usage_ledger import track_generation
        track_generation(session, reservation)
    return reservation


def resize_held_reservation_for_job(session, *, job_id: str,
                                    credits: int) -> CreditReservation:
    """Set a queued job's hold to its discovered source duration.

    Remote videos start with a one-credit hold because their duration is not
    trusted until the worker reads YouTube metadata. The worker calls this
    before downloading media. Replays are idempotent, and an increase cannot
    take the account below zero.
    """
    if type(credits) is not int or credits <= 0:
        raise ValueError("reservation must be positive")
    reservation = session.execute(
        select(CreditReservation).where(CreditReservation.job_id == job_id)
    ).scalar_one_or_none()
    if reservation is None:
        raise ValueError("job has no credit reservation")
    _lock_user(session, reservation.user_id)
    session.refresh(reservation)
    if reservation.status is not ReservationStatus.held:
        return reservation
    if reservation.credits == credits:
        return reservation

    available_with_current_hold = balance(session, reservation.user_id) \
        + reservation.credits
    if available_with_current_hold < credits:
        raise InsufficientCredits(credits, available_with_current_hold)
    reservation.credits = credits
    session.flush()
    from usage_ledger import track_generation
    track_generation(session, reservation)
    return reservation


def commit(session, *, reservation_id: str, quantity: float = 0.0,
           unit: str = "seconds", kind: str = "clip_job",
           meta: dict | None = None, credits_consumed: int | None = None) -> UsageEvent | None:
    """Convert a hold into consumed usage. Replaying returns None (already
    settled) instead of writing a second UsageEvent."""
    reservation = session.get(CreditReservation, reservation_id)
    if reservation is None:
        return None
    _lock_user(session, reservation.user_id)
    session.refresh(reservation)
    if reservation.status is not ReservationStatus.held:
        return None

    charge = reservation.credits if credits_consumed is None else credits_consumed
    if type(charge) is not int or not 0 <= charge <= reservation.credits:
        raise ValueError("charge exceeds reservation")

    reservation.status = ReservationStatus.committed
    reservation.settled_at = utcnow()

    event = UsageEvent(
        user_id=reservation.user_id, job_id=reservation.job_id, kind=kind,
        credits=charge, quantity=quantity, unit=unit,
        meta=meta)
    session.add(event)
    session.flush()
    from usage_ledger import reservation_settled
    reservation_settled(session, reservation, charge=charge, quantity=quantity, unit=unit)
    return event


def release(session, *, reservation_id: str) -> bool:
    """Return held credits in full. This is what makes a failed or cancelled
    job free. Idempotent."""
    reservation = session.get(CreditReservation, reservation_id)
    if reservation is None:
        return False
    _lock_user(session, reservation.user_id)
    session.refresh(reservation)
    if reservation.status is not ReservationStatus.held:
        return False
    reservation.status = ReservationStatus.released
    reservation.settled_at = utcnow()
    session.flush()
    from usage_ledger import reservation_settled
    reservation_settled(session, reservation, charge=None)
    return True


def release_for_job(session, *, job_id: str) -> bool:
    reservation = session.execute(
        select(CreditReservation).where(CreditReservation.job_id == job_id)
    ).scalar_one_or_none()
    if reservation is None:
        return False
    released = release(session, reservation_id=reservation.id)
    from usage_ledger import settle_project
    settle_project(session, user_id=reservation.user_id, project_id=job_id,
                   success=False)
    return released


def commit_for_job(session, *, job_id: str, quantity: float = 0.0,
                   meta: dict | None = None):
    reservation = session.execute(
        select(CreditReservation).where(CreditReservation.job_id == job_id)
    ).scalar_one_or_none()
    if reservation is None:
        return None
    job = session.get(Job, job_id)
    if job and job.status in (JobStatus.failed, JobStatus.cancelled):
        release_for_job(session, job_id=job_id)
        return None
    # Nobody pays for a video the product is refusing to hand over.
    #
    # This check lives HERE, not at the call sites, because three separate
    # places settle a successful job: the queue on success, the worker after
    # it, and the stale-hold sweeper that runs from the usage ledger on a
    # timer. The sweeper is the dangerous one - it would charge a held export
    # minutes later with nobody watching. A caller cannot forget a check it
    # cannot see.
    #
    # The reservation simply stays held, which is already its correct resting
    # place: reserved, not charged, and returnable in full if the export is
    # rejected.
    from export_settlement import deferred
    if deferred(session, job_id):
        return None
    event = commit(session, reservation_id=reservation.id, quantity=quantity,
                   kind=f"{job.kind.value}_job" if job else "clip_job", meta=meta)
    from usage_ledger import settle_project
    settle_project(session, user_id=reservation.user_id, project_id=job_id)
    return event


# --------------------------------------------------------------------------- #
# account limits
# --------------------------------------------------------------------------- #

def effective_limit(user: User | None, field: str, plan_key: str) -> int:
    override = getattr(user, field, None) if user else None
    return int(override) if override is not None else int(BETA_PLAN[plan_key])


def check_concurrent_jobs(session, user_id: str) -> None:
    user = session.get(User, user_id)
    limit = effective_limit(user, "max_concurrent_jobs", "max_concurrent_jobs")
    active = active_job_count(session, user_id)
    if active >= limit:
        raise LimitExceeded("concurrent jobs", limit, int(active))


def check_storage(session, user_id: str, incoming_bytes: int = 0) -> None:
    from db import Asset  # local import: avoids a cycle at module import time
    user = session.get(User, user_id)
    limit = effective_limit(user, "max_storage_bytes", "max_storage_bytes")
    used = session.execute(
        select(func.coalesce(func.sum(Asset.size_bytes), 0)).where(
            Asset.user_id == user_id, Asset.deleted_at.is_(None))
    ).scalar_one()
    if int(used) + int(incoming_bytes) > limit:
        raise LimitExceeded("storage", limit, int(used))
