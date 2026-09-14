"""jobqueue.py — durable job state and worker coordination.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

WHAT THIS REPLACES
------------------
Upstream held job state in module-level dicts (`jobs`, `saas_jobs`, ...). An
API restart lost every in-flight job, a crashed worker stranded one forever,
and nothing could run the API and the worker as separate processes. All three
are disqualifying for a paid service.

MODEL
-----
**Postgres is the source of truth.** Redis, when configured, is only a wake-up
hint so a worker does not have to poll; losing Redis entirely degrades to
polling and loses no work. That ordering matters: a queue that holds the only
copy of a job will eventually drop one.

A worker `claim()`s a queued row (atomically, so two workers cannot take the
same job), `heartbeat()`s while it runs, and finishes into a terminal state.
A claimed row whose heartbeat has gone stale is reclaimable — that is how a
crashed worker's job gets picked up rather than hanging forever.

Retries are bounded by `max_attempts`. When they are exhausted the row lands in
`failed`, which is terminal and durable: "we lost it" is never a silent state.
"""

import logging
import os
import socket
import time
from datetime import timedelta

from sqlalchemy import and_, func, or_, select, update

from db import (JobKind, Job, JobAttempt, JobStatus, TERMINAL_JOB_STATUSES, as_aware,
                utcnow)

log = logging.getLogger("jobqueue")

# How long a claimed job may go without a heartbeat before another worker may
# take it. Generous: reclaiming a job that is merely slow means doing the work
# twice, which costs money.
STALE_AFTER = timedelta(seconds=int(
    os.environ.get("JOB_STALE_SECONDS", "900")))

HEARTBEAT_INTERVAL = int(os.environ.get("JOB_HEARTBEAT_SECONDS", "30"))

QUEUE_KEY = os.environ.get("JOB_QUEUE_KEY", "jobs:ready")


def worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


# --------------------------------------------------------------------------- #
# operator kill switch
# --------------------------------------------------------------------------- #

_KILL_SWITCH_KEY = "ops:accepting_jobs"


def accepting_jobs(redis_client=None) -> bool:
    """False when an operator has paused intake. Existing jobs still drain."""
    if os.environ.get("ACCEPT_NEW_JOBS", "true").lower() in ("0", "false", "no"):
        return False
    if redis_client is not None:
        try:
            value = redis_client.get(_KILL_SWITCH_KEY)
            if value is not None:
                return value.decode() if isinstance(value, bytes) else str(value) \
                    not in ("0", "false", "no")
        except Exception:
            # Redis being down must not stop the product from taking work.
            log.warning("kill-switch read failed; defaulting to accepting")
    return True


def set_accepting_jobs(redis_client, accepting: bool) -> None:
    if redis_client is None:
        raise RuntimeError("kill switch needs Redis")
    redis_client.set(_KILL_SWITCH_KEY, "1" if accepting else "0")


# --------------------------------------------------------------------------- #
# enqueue
# --------------------------------------------------------------------------- #

def enqueue(session, *, user_id: str, params: dict | None = None,
            source_asset_id: str | None = None,
            idempotency_key: str | None = None,
            kind: JobKind = JobKind.clip,
            max_attempts: int = 3, redis_client=None) -> tuple[Job, bool]:
    """Create a queued job. Returns (job, created).

    `idempotency_key` is unique per user, so a double-clicked button or a
    retried HTTP request returns the original job instead of starting - and
    charging for - a second one."""
    from approval_beta import require_generation
    require_generation(session, user_id)
    if idempotency_key:
        existing = session.execute(
            select(Job).where(Job.user_id == user_id,
                              Job.idempotency_key == idempotency_key)
        ).scalar_one_or_none()
        if existing is not None:
            return existing, False

    job = Job(user_id=user_id, params=params, source_asset_id=source_asset_id,
              idempotency_key=idempotency_key, status=JobStatus.queued,
              kind=kind, max_attempts=max_attempts)
    session.add(job)
    session.flush()

    if redis_client is not None:
        try:
            redis_client.lpush(QUEUE_KEY, job.id)
        except Exception:
            # The row is already durable; a worker will find it by polling.
            log.warning("queue notify failed for job %s; falling back to poll",
                        job.id)
    return job, True


# --------------------------------------------------------------------------- #
# claim
# --------------------------------------------------------------------------- #

def _claimable(now):
    """Queued, or claimed/running with a dead worker."""
    stale_before = now - STALE_AFTER
    return and_(or_(Job.stage.is_(None), Job.stage != 'awaiting_review'), or_(
        Job.status == JobStatus.queued,
        and_(Job.status.in_([JobStatus.claimed, JobStatus.running]),
             or_(Job.heartbeat_at.is_(None), Job.heartbeat_at < stale_before)),
    ))


def claim(session, *, worker: str | None = None) -> Job | None:
    """Atomically take one job. Returns None when there is nothing to do.

    The UPDATE ... WHERE status-still-matches is what makes this safe with
    several workers: exactly one of them changes the row, and the losers see
    zero rows updated and try the next candidate."""
    worker = worker or worker_id()
    now = utcnow()

    candidates = session.execute(
        select(Job.id).where(
            _claimable(now),
            Job.cancel_requested_at.is_(None),
            Job.attempt_count < Job.max_attempts,
        ).order_by(Job.created_at).limit(10)
    ).scalars().all()

    for job_id in candidates:
        result = session.execute(
            update(Job)
            .where(Job.id == job_id, _claimable(utcnow()))
            .values(status=JobStatus.claimed, claimed_by=worker,
                    claimed_at=utcnow(), heartbeat_at=utcnow(),
                    attempt_count=Job.attempt_count + 1)
        )
        if result.rowcount == 1:
            session.commit()
            job = session.get(Job, job_id)
            # The UPDATE above is Core-level and bypasses the ORM identity map,
            # so a previously-loaded instance still holds pre-claim values.
            # Refresh before anyone reads claimed_by / attempt_count off it.
            session.refresh(job)
            session.add(JobAttempt(job_id=job.id,
                                   attempt_number=job.attempt_count,
                                   worker_id=worker))
            session.commit()
            return job
        session.rollback()
    return None


def heartbeat(session, *, job_id: str, progress: int | None = None,
              stage: str | None = None) -> bool:
    """Prove the worker is alive. Returns False once the job is terminal or
    cancelled, which is the worker's signal to stop."""
    job = session.get(Job, job_id)
    if job is None:
        return False
    # The API and worker use different processes/sessions. With
    # expire_on_commit=False this session may otherwise keep the version it
    # loaded when the job was claimed and never observe a cancellation written
    # by the API.
    session.refresh(job)
    if job.status in TERMINAL_JOB_STATUSES:
        return False
    job.heartbeat_at = utcnow()
    if job.status is JobStatus.claimed:
        job.status = JobStatus.running
        job.started_at = job.started_at or utcnow()
    if progress is not None:
        job.progress = max(0, min(100, int(progress)))
    if stage:
        job.stage = stage
    session.commit()
    return job.cancel_requested_at is None


# --------------------------------------------------------------------------- #
# finish
# --------------------------------------------------------------------------- #

def _close_attempt(session, job: Job, outcome: str, error_code=None,
                   internal_error=None):
    attempt = session.execute(
        select(JobAttempt).where(JobAttempt.job_id == job.id,
                                 JobAttempt.attempt_number == job.attempt_count)
    ).scalar_one_or_none()
    if attempt is not None and attempt.finished_at is None:
        attempt.finished_at = utcnow()
        attempt.outcome = outcome
        attempt.error_code = error_code
        attempt.internal_error = internal_error


def succeed(session, *, job_id: str, quantity: float = 0.0) -> bool:
    """Terminal. Idempotent: replaying is a no-op, not a second settlement."""
    try:
        job = session.get(Job, job_id, execution_options={"populate_existing": True})
    except Exception:
        session.rollback()
        job = session.get(Job, job_id, execution_options={"populate_existing": True})
    if job is not None:
        import entitlements
        entitlements._lock_user(session, job.user_id)
    if job is None or job.status in TERMINAL_JOB_STATUSES:
        return False
    if job.cancel_requested_at is not None:
        mark_cancelled(session, job_id=job_id)
        return False
    job.status = JobStatus.succeeded
    job.progress = 100
    job.finished_at = utcnow()
    _close_attempt(session, job, "succeeded")
    session.flush()
    entitlements.commit_for_job(session, job_id=job.id, quantity=quantity)
    session.commit()
    return True


def fail(session, *, job_id: str, error_code: str = "internal_error",
         user_message: str = "Processing failed.",
         internal_error: str | None = None, retryable: bool = True,
         redis_client=None) -> bool:
    """Record a failure.

    If attempts remain and the failure is retryable the job returns to
    `queued`; otherwise it lands in `failed`, which is terminal and durable.
    Either way `internal_error` (traces, paths) stays out of `error_message`,
    which is the only field the browser sees."""
    job = session.get(Job, job_id)
    if job is not None:
        import entitlements
        entitlements._lock_user(session, job.user_id)
        session.refresh(job)
    if job is None or job.status in TERMINAL_JOB_STATUSES:
        return False

    _close_attempt(session, job, "failed", error_code, internal_error)
    can_retry = retryable and job.attempt_count < job.max_attempts

    if can_retry:
        job.status = JobStatus.queued
        job.claimed_by = None
        job.claimed_at = None
        job.heartbeat_at = None
        session.commit()
        if redis_client is not None:
            try:
                redis_client.lpush(QUEUE_KEY, job.id)
            except Exception:
                log.warning("requeue notify failed for %s", job.id)
        return False

    job.status = JobStatus.failed
    job.finished_at = utcnow()
    job.error_code = error_code
    job.error_message = user_message
    job.internal_error = internal_error
    session.flush()
    entitlements.release_for_job(session, job_id=job.id)
    session.commit()
    return True


def request_cancel(session, *, job_id: str, user_id: str) -> bool:
    """Cooperative cancel. A queued job stops immediately; a running one is
    marked and the worker's next heartbeat tells it to stop."""
    import entitlements
    if session.execute(select(Job.id).where(
            Job.id == job_id, Job.user_id == user_id)).scalar_one_or_none() is None:
        return False
    entitlements._lock_user(session, user_id)
    job = session.execute(select(Job).where(
        Job.id == job_id, Job.user_id == user_id
    ).execution_options(populate_existing=True)).scalar_one_or_none()
    if job is None or job.user_id != user_id:
        return False
    if job.status in TERMINAL_JOB_STATUSES:
        return False
    job.cancel_requested_at = utcnow()
    if job.status is JobStatus.queued:
        job.status = JobStatus.cancelled
        job.finished_at = utcnow()
        session.flush()
        entitlements.release_for_job(session, job_id=job.id)
    session.commit()
    return True


def mark_cancelled(session, *, job_id: str) -> bool:
    job = session.get(Job, job_id)
    if job is not None:
        import entitlements
        entitlements._lock_user(session, job.user_id)
        session.refresh(job)
    if job is None or job.status in TERMINAL_JOB_STATUSES:
        return False
    job.status = JobStatus.cancelled
    job.finished_at = utcnow()
    _close_attempt(session, job, "cancelled")
    session.flush()
    entitlements.release_for_job(session, job_id=job.id)
    session.commit()
    return True


# --------------------------------------------------------------------------- #
# reconciliation
# --------------------------------------------------------------------------- #

def reconcile_stale(session, *, redis_client=None) -> dict:
    """Run at startup and periodically.

    Jobs whose worker died are requeued if attempts remain, and pushed to a
    terminal `failed` otherwise. Without this a crash leaves rows claimed
    forever and the customer sees a job that never finishes and never fails."""
    now = utcnow()
    stale_before = now - STALE_AFTER
    stuck = session.execute(
        select(Job).where(
            Job.status.in_([JobStatus.claimed, JobStatus.running]),
            or_(Job.heartbeat_at.is_(None), Job.heartbeat_at < stale_before),
        )
    ).scalars().all()

    requeued = failed = 0
    for job in stuck:
        import entitlements
        entitlements._lock_user(session, job.user_id)
        session.refresh(job)
        if job.status not in (JobStatus.claimed, JobStatus.running):
            continue
        if job.heartbeat_at and as_aware(job.heartbeat_at) >= stale_before:
            continue
        if job.cancel_requested_at:
            mark_cancelled(session, job_id=job.id)
            continue
        if job.attempt_count < job.max_attempts:
            job.status = JobStatus.queued
            job.claimed_by = None
            job.claimed_at = None
            job.heartbeat_at = None
            requeued += 1
            if redis_client is not None:
                try:
                    redis_client.lpush(QUEUE_KEY, job.id)
                except Exception:
                    pass
        else:
            job.status = JobStatus.failed
            job.finished_at = now
            job.error_code = "worker_lost"
            job.error_message = ("Processing stopped unexpectedly. Your credits "
                                 "were not charged.")
            job.internal_error = (f"no heartbeat since "
                                  f"{as_aware(job.heartbeat_at)}")
            _close_attempt(session, job, "abandoned", "worker_lost")
            session.flush()
            entitlements.release_for_job(session, job_id=job.id)
            failed += 1
    session.commit()
    if requeued or failed:
        log.info("reconciled stale jobs", extra={"requeued": requeued,
                                                 "failed": failed})
    return {"requeued": requeued, "failed": failed, "scanned": len(stuck)}


# --------------------------------------------------------------------------- #
# metrics
# --------------------------------------------------------------------------- #

def queue_metrics(session) -> dict:
    now = utcnow()
    rows = session.execute(
        select(Job.status, func.count(Job.id)).group_by(Job.status)
    ).all()
    by_status = {str(getattr(s, "value", s)): int(c) for s, c in rows}
    stale = session.execute(
        select(func.count(Job.id)).where(
            Job.status.in_([JobStatus.claimed, JobStatus.running]),
            or_(Job.heartbeat_at.is_(None),
                Job.heartbeat_at < now - STALE_AFTER))
    ).scalar_one()
    return {
        "byStatus": by_status,
        "queueDepth": by_status.get("queued", 0),
        "running": by_status.get("running", 0) + by_status.get("claimed", 0),
        "staleJobs": int(stale),
    }


def wait_for_work(redis_client, timeout: int = 5) -> str | None:
    """Block briefly for a queue hint. None means "go poll the database"."""
    if redis_client is None:
        time.sleep(min(timeout, 2))
        return None
    try:
        item = redis_client.brpop(QUEUE_KEY, timeout=timeout)
        if item:
            value = item[1]
            return value.decode() if isinstance(value, bytes) else str(value)
    except Exception:
        log.warning("queue wait failed; falling back to poll")
        time.sleep(1)
    return None
