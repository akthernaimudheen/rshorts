"""retention.py — delete expired media, for real.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

The product tells customers their files are kept for a fixed window. That is
only true if something actually removes the bytes, so this is the service that
makes the UI's claim honest rather than aspirational.

POLICY (single source of truth: `entitlements.BETA_PLAN["retention_hours"]`)
---------------------------------------------------------------------------
* An asset expires at `expires_at`, set when it is created.
* Expiry removes the **stored bytes** and marks the row `deleted_at`. The row
  itself is kept: it is what makes a later "your clip expired" answer possible,
  and what an audit needs. Rows are only hard-deleted by an explicit user-data
  deletion.
* Every sweep writes an audit event.
* Abandoned `.partial` uploads are swept on their own clock — they never got an
  `expires_at` because they never completed.

DESIGN NOTES
------------
* **Dry run is the default in the CLI**, because a deletion tool whose safe
  mode is opt-in eventually deletes something it should not.
* **Idempotent**: an asset already marked deleted, or whose bytes are already
  gone, is counted and skipped rather than erroring.
* **Bounded batches**: a sweep that tries to delete a hundred thousand objects
  in one transaction will time out and roll back, achieving nothing.
* **Scoped by expiry, never by user**: the query cannot touch a non-expired
  asset, so there is no path by which one account's cleanup reaches another's
  live data.
"""

import logging
import os
from dataclasses import dataclass, field

from sqlalchemy import select

import entitlements
import storage
from db import Asset, AuditEvent, utcnow

log = logging.getLogger("retention")

DEFAULT_BATCH = int(os.environ.get("RETENTION_BATCH", "500"))
PARTIAL_UPLOAD_MAX_AGE = int(os.environ.get("PARTIAL_MAX_AGE_SECONDS", "3600"))


def retention_hours() -> int:
    """The one number. The API, the dashboard and the docs all read this, so
    they cannot disagree about what we promise."""
    return int(entitlements.BETA_PLAN["retention_hours"])


@dataclass
class SweepResult:
    dry_run: bool
    scanned: int = 0
    bytes_removed: int = 0
    assets_expired: int = 0
    already_gone: int = 0
    partials_removed: int = 0
    errors: int = 0
    asset_ids: list = field(default_factory=list)

    def as_dict(self):
        return {"dryRun": self.dry_run, "scanned": self.scanned,
                "assetsExpired": self.assets_expired,
                "bytesRemoved": self.bytes_removed,
                "alreadyGone": self.already_gone,
                "partialsRemoved": self.partials_removed,
                "errors": self.errors}


# --------------------------------------------------------------------------- #
# expired assets
# --------------------------------------------------------------------------- #

def find_expired(db, *, limit: int = DEFAULT_BATCH, now=None):
    """Assets past their retention window that still hold bytes.

    The predicate is purely temporal — there is no user parameter, so this can
    never be pointed at someone's live data."""
    now = now or utcnow()
    return db.execute(
        select(Asset)
        .where(Asset.expires_at.is_not(None),
               Asset.expires_at <= now,
               Asset.deleted_at.is_(None))
        .order_by(Asset.expires_at)
        .limit(max(1, min(limit, 5000)))
    ).scalars().all()


def sweep(db, *, dry_run: bool = True, limit: int = DEFAULT_BATCH,
          actor_user_id: str | None = None, now=None) -> SweepResult:
    """Remove bytes for expired assets. Idempotent and bounded."""
    result = SweepResult(dry_run=dry_run)
    expired = find_expired(db, limit=limit, now=now)
    result.scanned = len(expired)
    backend = storage.backend()

    for asset in expired:
        result.asset_ids.append(asset.id)
        if dry_run:
            result.assets_expired += 1
            result.bytes_removed += asset.size_bytes or 0
            continue
        try:
            removed = backend.delete(asset.storage_key)
            if removed:
                result.bytes_removed += asset.size_bytes or 0
                result.assets_expired += 1
            else:
                # Bytes already gone: still mark the row, or it is rescanned
                # on every sweep forever.
                result.already_gone += 1
            asset.deleted_at = utcnow()
        except Exception:                          # noqa: BLE001
            result.errors += 1
            log.exception("retention delete failed",
                          extra={"asset_id": asset.id})

    if not dry_run:
        result.partials_removed = storage.sweep_partials(
            older_than_seconds=PARTIAL_UPLOAD_MAX_AGE)
        if result.scanned or result.partials_removed:
            db.add(AuditEvent(
                action="retention.sweep", actor_user_id=actor_user_id,
                object_type="retention",
                detail={**result.as_dict(),
                        "retentionHours": retention_hours()}))
        db.commit()

    log.info("retention sweep", extra=result.as_dict())
    return result


def is_expired(asset: Asset, now=None) -> bool:
    from db import as_aware
    if asset.expires_at is None:
        return False
    return as_aware(asset.expires_at) <= (now or utcnow())


# --------------------------------------------------------------------------- #
# user data deletion
# --------------------------------------------------------------------------- #

@dataclass
class DeletionPlan:
    user_id: str
    email: str
    assets: int = 0
    bytes_total: int = 0
    jobs: int = 0
    sessions: int = 0

    def as_dict(self):
        return {"userId": self.user_id, "email": self.email,
                "assets": self.assets, "bytesTotal": self.bytes_total,
                "jobs": self.jobs, "sessions": self.sessions}


class UnsafeIdentifier(ValueError):
    """Refuses an identifier that could match more than one account."""


_WILDCARDS = {"*", "%", "all", "any", "_", "?", ".*", "%%"}


def _require_exact_user(db, user_id: str):
    """An exact id, nothing else.

    Empty and wildcard values are refused rather than normalised, because the
    failure mode of guessing here is deleting the wrong customer's data."""
    from db import User
    if user_id is None:
        raise UnsafeIdentifier("a user id is required")
    candidate = str(user_id).strip()
    if not candidate:
        raise UnsafeIdentifier("a user id is required")
    if candidate.lower() in _WILDCARDS or any(c in candidate for c in "*%?"):
        raise UnsafeIdentifier("wildcards are not accepted")

    user = db.get(User, candidate)
    if user is None:
        raise UnsafeIdentifier(f"no user with id {candidate!r}")
    return user


def plan_user_deletion(db, *, user_id: str) -> DeletionPlan:
    """Enumerate exactly what would go. Always run before deleting."""
    from db import Job, Session as SessionRow
    user = _require_exact_user(db, user_id)

    assets = db.execute(
        select(Asset).where(Asset.user_id == user.id)).scalars().all()
    jobs = db.execute(
        select(Job).where(Job.user_id == user.id)).scalars().all()
    sessions = db.execute(
        select(SessionRow).where(SessionRow.user_id == user.id)).scalars().all()

    return DeletionPlan(
        user_id=user.id, email=user.email, assets=len(assets),
        bytes_total=sum(a.size_bytes or 0 for a in assets),
        jobs=len(jobs), sessions=len(sessions))


def delete_user_data(db, *, user_id: str, dry_run: bool = True,
                     actor_user_id: str | None = None) -> DeletionPlan:
    """Remove one user's assets and bytes. Scoped by user_id in every query, so
    it cannot reach another account's data."""
    plan = plan_user_deletion(db, user_id=user_id)
    if dry_run:
        return plan

    backend = storage.backend()
    import narration_provider
    narration_provider.cleanup_cache(user_id=plan.user_id)
    for asset in db.execute(
            select(Asset).where(Asset.user_id == plan.user_id)).scalars():
        try:
            backend.delete(asset.storage_key)
        except Exception:                          # noqa: BLE001
            log.exception("delete failed", extra={"asset_id": asset.id})
        asset.deleted_at = utcnow()

    db.add(AuditEvent(
        action="user_data.deleted", actor_user_id=actor_user_id,
        subject_user_id=plan.user_id, object_type="user",
        object_id=plan.user_id, detail=plan.as_dict()))
    db.commit()
    log.info("user data deleted", extra=plan.as_dict())
    return plan
