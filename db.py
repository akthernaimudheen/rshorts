"""db.py — persistence layer for the commercial beta.

FIRST-PARTY MODULE. Designed and written for this fork. It is NOT a
reimplementation of the deleted `cloud/` package: that code carried separate
commercial restrictions, was removed from the tree and its history, and has not
been read, copied, translated or derived from in building this schema.

Design notes worth keeping in mind when extending:

* **UUID primary keys everywhere.** Sequential ids leak volume and make object
  references guessable; storage keys in particular must not be enumerable.
* **Credits are double-entry-ish, not a counter.** A balance you decrement is
  impossible to audit and loses money on crashes. Instead: `credit_grants` add
  balance, `credit_reservations` hold it while a job runs, and `usage_events`
  record what was actually consumed. A crashed job releases its reservation and
  the user is made whole. See entitlements.py.
* **Jobs are the source of truth in Postgres**, not in a process dict. Workers
  claim, heartbeat and finish rows; an API restart loses nothing.
* **Billing tables exist but are inert.** They are shaped for Stripe so the
  beta does not have to be migrated later, and nothing writes to them yet.
"""

import enum
import os
import uuid
from decimal import Decimal
from datetime import datetime, timezone

from sqlalchemy import (JSON, BigInteger, Boolean, CheckConstraint, DateTime,
                        Enum, ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint, Numeric, create_engine, func)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import (DeclarativeBase, Mapped, mapped_column,
                            relationship, sessionmaker)


# --------------------------------------------------------------------------- #
# engine / session
# --------------------------------------------------------------------------- #

def database_url() -> str:
    """Postgres DSN. No default in production — an unset DATABASE_URL there is
    a misconfiguration we want to fail loudly on, not silently paper over with
    a local SQLite file that would appear to work and lose every row."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        # SQLAlchemy 2 wants the driver named explicitly.
        if url.startswith("postgres://"):
            url = url.replace("postgres://", "postgresql+psycopg://", 1)
        elif url.startswith("postgresql://"):
            url = url.replace("postgresql://", "postgresql+psycopg://", 1)
        return url
    if os.environ.get("APP_ENV", "development").lower() == "production":
        raise RuntimeError(
            "DATABASE_URL is required in production. Refusing to start with an "
            "implicit local database.")
    # Local development / tests only.
    return "sqlite+pysqlite:///./local_dev.sqlite3"


def _engine_kwargs(url: str) -> dict:
    if url.startswith("sqlite"):
        # Tests and local dev share one in-process connection.
        return {"connect_args": {"check_same_thread": False}}
    
    # For transaction poolers like PgBouncer (e.g. Supabase port 6543),
    # client-side connection pooling hoards idle connections and exhausts PgBouncer
    # slots (ECHECKOUTTIMEOUT). NullPool lets PgBouncer manage server pooling.
    if ":6543" in url or os.environ.get("DB_USE_NULL_POOL", "").lower() in ("true", "1"):
        from sqlalchemy.pool import NullPool
        kwargs = {
            "poolclass": NullPool,
            "pool_pre_ping": True,
        }
    else:
        kwargs = {
            "pool_size": int(os.environ.get("DB_POOL_SIZE", "5")),
            "max_overflow": int(os.environ.get("DB_MAX_OVERFLOW", "5")),
            "pool_timeout": int(os.environ.get("DB_POOL_TIMEOUT", "30")),
            "pool_pre_ping": True,       # survive a Postgres restart / idle cull
            "pool_recycle": 1800,
        }
    # For psycopg3 with transaction poolers like PgBouncer (Supabase port 6543):
    # Disable prepared statements to prevent "prepared statement _pg3_0 already exists" errors.
    if "postgresql" in url or "postgres" in url:
        kwargs["connect_args"] = {"prepare_threshold": None}
    return kwargs


_url = database_url()
engine = create_engine(_url, future=True, **_engine_kwargs(_url))
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)


def uid() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_aware(value: datetime | None) -> datetime | None:
    """Force a stored timestamp to be timezone-aware UTC.

    Postgres hands back aware datetimes for `timestamptz`; SQLite has no
    timezone type and hands back naive ones. Comparing the two raises
    TypeError, so every read-side comparison against utcnow() goes through
    here rather than each call site guessing which backend it is on."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class Base(DeclarativeBase):
    pass


# Portable UUID column: native uuid on Postgres, 36-char text on SQLite so the
# same models drive local tests.
def _uuid_col(*args, **kw):
    """*args carries ForeignKey(...) and friends through to mapped_column."""
    return mapped_column(
        PGUUID(as_uuid=False).with_variant(String(36), "sqlite"), *args, **kw)


def _json_col(*args, **kw):
    """JSONB on Postgres; SQLAlchemy's generic JSON on SQLite so dicts still
    round-trip in local dev and tests (plain Text cannot bind a dict)."""
    return mapped_column(JSONB().with_variant(JSON, "sqlite"), *args, **kw)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(),
        onupdate=func.now(), nullable=False)


# --------------------------------------------------------------------------- #
# enums
# --------------------------------------------------------------------------- #

class UserRole(str, enum.Enum):
    user = "user"
    admin = "admin"


class UserStatus(str, enum.Enum):
    pending_verification = "pending_verification"
    active = "active"
    suspended = "suspended"
    deletion_requested = "deletion_requested"


class JobKind(str, enum.Enum):
    """What a job produces.

    A discriminator column rather than a flag inside `params`, because the
    worker routes on it and the queue filters on it: both want an indexed
    column, and a JSON probe would make "how many faceless jobs are queued?"
    a table scan.

    `clip` is the default so every existing row keeps its meaning without a
    data migration.
    """

    clip = "clip"            # long source -> short vertical clips
    faceless = "faceless"    # topic -> narrated short, no source upload
    ranking = "ranking"      # several sources -> one countdown


class JobStatus(str, enum.Enum):
    """`queued -> claimed -> running -> (succeeded | failed | cancelled)`.

    succeeded/failed/cancelled are terminal: a worker must never move a row out
    of them, so a duplicate delivery cannot resurrect finished work."""
    queued = "queued"
    claimed = "claimed"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


TERMINAL_JOB_STATUSES = frozenset({
    JobStatus.succeeded, JobStatus.failed, JobStatus.cancelled})


class AssetKind(str, enum.Enum):
    upload = "upload"          # what the user gave us
    clip = "clip"              # what we produced
    thumbnail = "thumbnail"


class ReservationStatus(str, enum.Enum):
    held = "held"
    committed = "committed"
    released = "released"


# --------------------------------------------------------------------------- #
# accounts
# --------------------------------------------------------------------------- #

class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    # Case-insensitive uniqueness without relying on CITEXT.
    email_normalised: Mapped[str] = mapped_column(String(320), nullable=False)
    # Argon2id. Never a reversible or fast hash — see accounts.py.
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole, name="user_role"), default=UserRole.user, nullable=False)
    status: Mapped[UserStatus] = mapped_column(
        Enum(UserStatus, name="user_status"),
        default=UserStatus.pending_verification, nullable=False)
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)

    # Per-account ceilings. Nullable = fall back to the plan/env default, so
    # raising a single customer's limit never needs a deploy.
    max_concurrent_jobs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_storage_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    __table_args__ = (
        UniqueConstraint("email_normalised", name="uq_users_email_normalised"),
        Index("ix_users_status", "status"),
    )


class Session(Base):
    """Server-side sessions. The cookie carries an opaque id; everything about
    the session lives here so it can be revoked instantly — which a stateless
    JWT cannot do."""
    __tablename__ = "sessions"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    # The cookie value is hashed at rest: a leaked database dump must not hand
    # the reader live sessions.
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    csrf_secret: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # Coarse client fingerprint for the audit trail. Not used for authorisation.
    user_agent: Mapped[str | None] = mapped_column(String(400), nullable=True)
    ip_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    user: Mapped[User] = relationship()

    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_sessions_token_hash"),
        Index("ix_sessions_user", "user_id"),
        Index("ix_sessions_expires", "expires_at"),
    )


class Invitation(Base, TimestampMixin):
    """Registration is invite-only in the beta."""
    __tablename__ = "invitations"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    email_normalised: Mapped[str] = mapped_column(String(320), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    invited_by: Mapped[str | None] = _uuid_col(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False)
    redeemed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    redeemed_by: Mapped[str | None] = _uuid_col(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # Credits handed to the account on redemption.
    initial_credits: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False)

    __table_args__ = (
        UniqueConstraint("code_hash", name="uq_invitations_code_hash"),
        Index("ix_invitations_email", "email_normalised"),
    )


class EmailToken(Base):
    """Verification and password-reset tokens. Single-use, hashed, expiring."""
    __tablename__ = "email_tokens"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    purpose: Mapped[str] = mapped_column(String(40), nullable=False)  # verify|reset
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_email_tokens_hash"),
        Index("ix_email_tokens_user_purpose", "user_id", "purpose"),
    )


class ApiToken(Base, TimestampMixin):
    """Programmatic access. Stored hashed; the plaintext is shown once."""
    __tablename__ = "api_tokens"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)  # for display
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_api_tokens_hash"),
        Index("ix_api_tokens_user", "user_id"),
    )


# --------------------------------------------------------------------------- #
# assets
# --------------------------------------------------------------------------- #

class Asset(Base, TimestampMixin):
    """Anything on disk/object storage that belongs to a user.

    `storage_key` is an unguessable opaque id, never a filename. The original
    filename is kept only for display and download naming, sanitised."""
    __tablename__ = "assets"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[str | None] = _uuid_col(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=True)
    kind: Mapped[AssetKind] = mapped_column(
        Enum(AssetKind, name="asset_kind"), nullable=False)

    storage_key: Mapped[str] = mapped_column(String(200), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    duration_seconds: Mapped[float | None] = mapped_column(nullable=True)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Set when the upload actually finished. Incomplete uploads are swept.
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # Application-enforced retention. The UI must state the same number.
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)

    # Clip-specific presentation data (title, hook, score); null for uploads.
    meta: Mapped[str | None] = _json_col(nullable=True)

    __table_args__ = (
        UniqueConstraint("storage_key", name="uq_assets_storage_key"),
        Index("ix_assets_user_kind", "user_id", "kind"),
        Index("ix_assets_job", "job_id"),
        Index("ix_assets_expiry", "expires_at"),
    )


# --------------------------------------------------------------------------- #
# jobs
# --------------------------------------------------------------------------- #

class Job(Base, TimestampMixin):
    __tablename__ = "jobs"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[JobKind] = mapped_column(
        Enum(JobKind, name="job_kind"), default=JobKind.clip,
        server_default=JobKind.clip.value, nullable=False, index=True)
    status: Mapped[JobStatus] = mapped_column(
        Enum(JobStatus, name="job_status"), default=JobStatus.queued,
        nullable=False)

    # Same key twice => same job. Stops a double-clicked button or a retried
    # HTTP call from burning a second reservation.
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # assets.job_id -> jobs.id and jobs.source_asset_id -> assets.id form a
    # cycle, which leaves table creation order unresolvable. use_alter makes
    # this constraint a separate ALTER after both tables exist; without it
    # Postgres DDL ordering is ambiguous and SQLAlchemy warns it may become an
    # error.
    source_asset_id: Mapped[str | None] = _uuid_col(
        ForeignKey("assets.id", ondelete="SET NULL",
                   use_alter=True, name="fk_jobs_source_asset"),
        nullable=True)
    params: Mapped[str | None] = _json_col(nullable=True)

    # Resumability: the last stage that finished, so a retry restarts from
    # there instead of re-transcribing an hour of audio.
    stage: Mapped[str | None] = mapped_column(String(40), nullable=True)
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)

    # Worker liveness. A claimed row whose heartbeat has gone stale is
    # reclaimable; without this a crashed worker strands the job forever.
    claimed_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)

    # Operator-facing detail and a safe, user-facing message. Kept apart so
    # stack traces and paths never reach the browser.
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    internal_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key",
                         name="uq_jobs_user_idempotency"),
        Index("ix_jobs_user_created", "user_id", "created_at"),
        Index("ix_jobs_status", "status"),
        Index("ix_jobs_heartbeat", "status", "heartbeat_at"),
        CheckConstraint("progress >= 0 AND progress <= 100",
                        name="ck_jobs_progress_range"),
    )


class JobAttempt(Base):
    """One row per execution attempt — the audit trail for retries."""
    __tablename__ = "job_attempts"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    job_id: Mapped[str] = _uuid_col(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    worker_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    internal_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("job_id", "attempt_number", name="uq_job_attempt_no"),
        Index("ix_job_attempts_job", "job_id"),
    )


# --------------------------------------------------------------------------- #
# entitlements: grants -> reservations -> usage
# --------------------------------------------------------------------------- #

class CreditGrant(Base, TimestampMixin):
    """Positive balance. Admin-granted in the beta; Stripe-granted later."""
    __tablename__ = "credit_grants"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    credits: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(200), nullable=False)
    granted_by: Mapped[str | None] = _uuid_col(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    # Idempotency for future webhook-driven grants.
    external_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)

    __table_args__ = (
        UniqueConstraint("external_ref", name="uq_credit_grants_external_ref"),
        Index("ix_credit_grants_user", "user_id"),
        CheckConstraint("credits > 0", name="ck_credit_grants_positive"),
    )


class CreditReservation(Base, TimestampMixin):
    """Credits held while a job runs.

    Held -> committed on success, released on failure/cancel. The reservation
    is what makes "a failed job must not permanently consume credits" true by
    construction rather than by remembering to refund."""
    __tablename__ = "credit_reservations"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[str | None] = _uuid_col(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=True)
    credits: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ReservationStatus] = mapped_column(
        Enum(ReservationStatus, name="reservation_status"),
        default=ReservationStatus.held, nullable=False)
    settled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)

    __table_args__ = (
        # One live reservation per job: re-running settle/reserve is a no-op
        # rather than a second hold.
        UniqueConstraint("job_id", name="uq_credit_reservation_job"),
        Index("ix_credit_reservations_user_status", "user_id", "status"),
        CheckConstraint("credits > 0", name="ck_credit_reservations_positive"),
    )


class UsageEvent(Base):
    """What was actually consumed. Append-only; the billing record of truth."""
    __tablename__ = "usage_events"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[str | None] = _uuid_col(
        ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String(60), nullable=False)
    credits: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    quantity: Mapped[float] = mapped_column(default=0.0, nullable=False)
    unit: Mapped[str] = mapped_column(String(30), default="seconds",
                                      nullable=False)
    meta: Mapped[str | None] = _json_col(nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        Index("ix_usage_events_user_time", "user_id", "occurred_at"),
    )


# --------------------------------------------------------------------------- #
# audit + deletion
# --------------------------------------------------------------------------- #

class UsageOperation(Base):
    """Provider-independent accounting; the existing credit ledger owns balance.

    project_id is the durable job ID snapshot (kept after media/job deletion).
    Monetary values are integer millionths of currency, never binary floats.
    Unknown cost/usage is NULL, not a claim that an operation was free.
    """
    __tablename__ = "usage_operations"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    project_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    operation_id: Mapped[str] = mapped_column(String(160), nullable=False)
    reservation_id: Mapped[str | None] = _uuid_col(
        ForeignKey("credit_reservations.id", ondelete="SET NULL"), nullable=True)
    provider: Mapped[str] = mapped_column(String(60), nullable=False)
    provider_model: Mapped[str] = mapped_column(String(120), nullable=False)
    operation_type: Mapped[str] = mapped_column(String(60), nullable=False)
    usage_unit: Mapped[str] = mapped_column(String(30), nullable=False)
    estimated_usage: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    actual_usage: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    estimated_cost_micros: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    provider_cost_micros: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # NULL for beta credits: a credit grant is not cash revenue.
    user_charge_micros: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    credits_reserved: Mapped[int] = mapped_column(Integer, nullable=False)
    credits_to_charge: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    credits_consumed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    credits_refunded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="reserved", nullable=False)
    provider_request_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(60), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "operation_id", name="uq_usage_operation_user_key"),
        UniqueConstraint("reservation_id", name="uq_usage_operation_reservation"),
        Index("ix_usage_operations_user_time", "user_id", "created_at"),
        Index("ix_usage_operations_project_status", "project_id", "status"),
        CheckConstraint("credits_reserved >= 0 AND credits_to_charge >= 0 AND credits_consumed >= 0 AND credits_refunded >= 0", name="ck_operation_credits_positive"),
        CheckConstraint("credits_consumed + credits_refunded <= credits_reserved AND credits_to_charge <= credits_reserved", name="ck_operation_credits_ceiling"),
        CheckConstraint("estimated_usage >= 0 AND actual_usage >= 0", name="ck_operation_usage_positive"),
        CheckConstraint("estimated_cost_micros >= 0 AND provider_cost_micros >= 0 AND user_charge_micros >= 0", name="ck_operation_money_positive"),
        CheckConstraint("status IN ('reserved','running','awaiting_project','succeeded','failed','cancelled','unknown')", name="ck_operation_status"),
    )


class ProviderBudget(Base):
    """A shared provider dispatch lock and cooldown, not a wallet balance."""
    __tablename__ = "provider_budgets"
    provider: Mapped[str] = mapped_column(String(60), primary_key=True)
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UsageOperationEvent(Base):
    """Append-only lifecycle journal. No prompts, audio, headers or raw errors."""
    __tablename__ = "usage_operation_events"
    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    operation_id: Mapped[str] = _uuid_col(ForeignKey("usage_operations.id", ondelete="CASCADE"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    detail: Mapped[dict | None] = _json_col(nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    __table_args__ = (Index("ix_usage_operation_events_operation", "operation_id", "created_at"),)


class AuditEvent(Base):
    """Append-only administrative and security trail. Never contains secrets."""
    __tablename__ = "audit_events"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    actor_user_id: Mapped[str | None] = _uuid_col(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    subject_user_id: Mapped[str | None] = _uuid_col(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    object_type: Mapped[str | None] = mapped_column(String(60), nullable=True)
    object_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    detail: Mapped[str | None] = _json_col(nullable=True)
    ip_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        Index("ix_audit_action_time", "action", "occurred_at"),
        Index("ix_audit_subject", "subject_user_id"),
    )


class DeletionRequest(Base, TimestampMixin):
    __tablename__ = "deletion_requests"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    requested_by: Mapped[str | None] = _uuid_col(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    scope: Mapped[str] = mapped_column(String(40), default="account",
                                       nullable=False)  # account|assets
    status: Mapped[str] = mapped_column(String(30), default="pending",
                                        nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    assets_deleted: Mapped[int] = mapped_column(Integer, default=0,
                                                nullable=False)
    bytes_freed: Mapped[int] = mapped_column(BigInteger, default=0,
                                             nullable=False)

    __table_args__ = (Index("ix_deletion_requests_status", "status"),)


class StoryDraft(Base, TimestampMixin):
    """A story a creator is still working on, before any credit is spent.

    Held server-side rather than round-tripped through the browser, because the
    script carries the scene checker's own requirements: what each shot must
    show, and which plausible wrong answers to reject. A client able to send
    those back could send empty ones, and the verification gate would open from
    the outside. So the client edits narration and sees a sanitised view, and
    the authoritative story never leaves this table.

    `revision` increments on every regenerate and every edit, and the render
    request names the revision it approves. That is what stops a creator
    pressing "create" on the story they were reading while a regenerate they
    had already asked for was still in flight.
    """

    __tablename__ = "story_drafts"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    topic: Mapped[str] = mapped_column(String(400), nullable=False)
    style: Mapped[str] = mapped_column(String(40), nullable=False)
    content_mode: Mapped[str] = mapped_column(String(20), default="realistic",
                                              nullable=False)
    beats: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # The full validated script, exactly as the model returned it.
    script: Mapped[dict] = _json_col(nullable=False)
    # The 1-based beats the creator has edited since this story was written.
    stale_beats: Mapped[dict | None] = _json_col(nullable=True)
    job_id: Mapped[str | None] = _uuid_col(
        ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        Index("ix_story_drafts_user_created", "user_id", "created_at"),
    )


# --------------------------------------------------------------------------- #
# billing scaffolding — shaped for Stripe, inert in the beta
# --------------------------------------------------------------------------- #

class BillingCustomer(Base, TimestampMixin):
    __tablename__ = "billing_customers"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(30), default="stripe",
                                          nullable=False)
    provider_customer_id: Mapped[str | None] = mapped_column(
        String(120), nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "provider", name="uq_billing_customer_user"),
    )


class BillingSubscription(Base, TimestampMixin):
    __tablename__ = "billing_subscriptions"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider_subscription_id: Mapped[str | None] = mapped_column(
        String(120), nullable=True)
    plan_code: Mapped[str] = mapped_column(String(60), default="beta",
                                           nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="inactive",
                                        nullable=False)
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False)

    __table_args__ = (
        UniqueConstraint("provider_subscription_id",
                         name="uq_billing_sub_provider_id"),
        Index("ix_billing_sub_user", "user_id"),
    )


class BillingEvent(Base):
    """Webhook deliveries. `provider_event_id` unique = replay-safe by
    construction: a duplicate delivery violates the constraint instead of
    granting credits twice."""
    __tablename__ = "billing_events"

    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    provider: Mapped[str] = mapped_column(String(30), default="stripe",
                                          nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(160), nullable=False)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    payload: Mapped[str | None] = _json_col(nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("provider", "provider_event_id",
                         name="uq_billing_event_provider_id"),
    )


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def get_session():
    """FastAPI dependency: a request-scoped session that always closes."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def create_all_for_tests():
    """Schema for the local SQLite test database. Production schema is owned by
    Alembic migrations — never by create_all."""
    Base.metadata.create_all(engine)
