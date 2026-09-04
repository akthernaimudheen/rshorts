"""local_processor.py — controlled in-process job settlement for Phase 2.

FIRST-PARTY MODULE. **NOT the production worker and not production-ready.**

Phase 2 wires the API to the durable job store; the separate worker process is
Phase 3. This module exists so the API/database contract can be exercised
end-to-end now — a job can be driven to success, failure or cancellation and
the credit reservation settled exactly once — without pretending a worker
exists.

What it deliberately does NOT do: run in its own process, poll a queue, retry,
recover stale jobs, or perform the actual media pipeline. Those are Phase 3.
The settlement contract below is the part the real worker will reuse.
"""

import logging

import entitlements
import jobqueue
from db import AssetKind, JobStatus, utcnow

log = logging.getLogger("local_processor")


def settle_success(db, *, job_id: str, quantity_seconds: float = 0.0) -> bool:
    """Mark a job succeeded and convert its hold into usage. Exactly once:
    both calls are idempotent, so a replay cannot double-charge."""
    moved = jobqueue.succeed(db, job_id=job_id)
    entitlements.commit_for_job(db, job_id=job_id, quantity=quantity_seconds)
    db.commit()
    return moved


def settle_failure(db, *, job_id: str, error_code: str = "processing_failed",
                   user_message: str = "Processing failed.",
                   internal_error: str | None = None,
                   retryable: bool = False) -> bool:
    """Fail a job and return its credits.

    Release happens only when the job actually reached a terminal state. A
    retryable failure that requeued the job must keep the hold, or the retry
    would run unpaid."""
    terminal = jobqueue.fail(db, job_id=job_id, error_code=error_code,
                             user_message=user_message,
                             internal_error=internal_error,
                             retryable=retryable)
    if terminal:
        entitlements.release_for_job(db, job_id=job_id)
    db.commit()
    return terminal


def settle_cancellation(db, *, job_id: str) -> bool:
    moved = jobqueue.mark_cancelled(db, job_id=job_id)
    entitlements.release_for_job(db, job_id=job_id)
    db.commit()
    return moved


def attach_clip(db, *, job, user_id: str, storage_key: str, name: str,
                size_bytes: int, content_type: str = "video/mp4",
                duration_seconds: float | None = None, meta: dict | None = None):
    """Register a produced clip against a job, owned by the job's user.

    The real worker will call this too — which is why ownership and retention
    are set here rather than left to the caller to remember."""
    from datetime import timedelta

    from db import Asset
    asset = Asset(
        user_id=user_id, job_id=job.id, kind=AssetKind.clip,
        storage_key=storage_key, display_name=name, content_type=content_type,
        size_bytes=size_bytes, duration_seconds=duration_seconds,
        completed_at=utcnow(), meta=meta,
        expires_at=utcnow() + timedelta(
            hours=entitlements.BETA_PLAN["retention_hours"]))
    db.add(asset)
    db.flush()
    return asset


def run_to_completion(db, *, job_id: str, worker: str = "local-test") -> str:
    """Claim -> heartbeat -> succeed, for exercising the state machine."""
    claimed = jobqueue.claim(db, worker=worker)
    if claimed is None or claimed.id != job_id:
        return "not_claimed"
    jobqueue.heartbeat(db, job_id=job_id, progress=50, stage="processing")
    settle_success(db, job_id=job_id)
    return JobStatus.succeeded.value
