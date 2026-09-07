"""Approval-only intake; transactions share the existing account wallet."""
import os
from sqlalchemy import select, update
from api_security import SafeError
from db import (Base, Mapped, mapped_column, String, Integer, Boolean,
                CheckConstraint, DateTime, _uuid_col, ForeignKey, uid, utcnow,
                User, UserStatus, CreditReservation, ReservationStatus)
import accounts
import entitlements


class BetaControl(Base):
    __tablename__ = "beta_control"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    completed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    registration_open: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    generation_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    __table_args__ = (CheckConstraint("id = 1 AND completed >= 0 AND completed <= 40", name="ck_beta_cap"),)


class BetaApplication(Base):
    __tablename__ = "beta_applications"
    id: Mapped[str] = _uuid_col(primary_key=True, default=uid)
    user_id: Mapped[str] = _uuid_col(ForeignKey("users.id"), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    intended_use: Mapped[str] = mapped_column(String(2000), nullable=False)
    link: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    counted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (CheckConstraint("status IN ('pending','approved','rejected','suspended')", name="ck_beta_status"),)


class GoogleIdentity(Base):
    __tablename__ = "google_identities"
    subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    user_id: Mapped[str] = _uuid_col(ForeignKey("users.id"), nullable=False, unique=True)


class OAuthAttempt(Base):
    __tablename__ = "google_oauth_attempts"
    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(100), nullable=False)
    verifier: Mapped[str] = mapped_column(String(100), nullable=False)
    expires_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


def enabled():
    return os.environ.get("APPROVAL_BETA_ENABLED", "false").lower() == "true"


def controls(db, lock=False):
    if lock:
        db.execute(update(BetaControl).where(BetaControl.id == 1).values(id=1))
    row = db.get(BetaControl, 1, populate_existing=True)
    if row is None:
        raise SafeError(503, "Beta setup is incomplete.", code="beta_setup")
    return row


def application(db, user_id):
    return db.scalar(select(BetaApplication).where(BetaApplication.user_id == user_id))


def status(db, user):
    row = application(db, user.id)
    return row.status if row else "application_required"


def require_generation(db, user_id, job_id=None):
    if not enabled():
        return
    user = db.get(User, user_id, populate_existing=True)
    if user is None or user.status != UserStatus.active or status(db, user) != "approved":
        raise SafeError(403, "An approved beta account is required.", code="approval_required")
    if not controls(db).generation_enabled:
        raise SafeError(503, "Generation is paused.", code="generation_paused")
    import jobqueue
    if not jobqueue.accepting_jobs():
        raise SafeError(503, "Generation is paused.", code="generation_paused")
    if job_id:
        hold = db.scalar(select(CreditReservation).where(
            CreditReservation.job_id == job_id, CreditReservation.user_id == user_id,
            CreditReservation.status == ReservationStatus.held))
        if hold is None or hold.credits <= 0:
            raise SafeError(402, "This job has no credit reservation.", code="insufficient_credits")


def submit(db, user, *, name, intended_use, link=None):
    control = controls(db, lock=True)
    existing = application(db, user.id)
    if existing:
        return existing
    changed = db.execute(update(BetaControl).where(
        BetaControl.id == 1, BetaControl.registration_open.is_(True),
        BetaControl.completed < 40).values(completed=BetaControl.completed + 1)).rowcount
    if not changed:
        raise SafeError(409, "First beta intake closed.", code="intake_closed")
    db.refresh(control)
    if control.completed == 40:
        control.registration_open = False
    row = BetaApplication(user_id=user.id, name=name, intended_use=intended_use, link=link)
    db.add(row)
    accounts.audit(db, action="beta.applied", actor_user_id=user.id, subject_user_id=user.id)
    db.flush()
    return row


def review(db, admin, user_id, new_status, reason):
    controls(db, lock=True)
    row = application(db, user_id)
    if row is None:
        raise SafeError(404, "Application not found.", code="not_found")
    if user_id == admin.id:
        raise SafeError(400, "Use another administrator to review your account.")
    old = row.status
    row.status = new_status
    if new_status == "approved" and row.counted:
        entitlements.grant_credits(db, user_id=user_id, credits=30,
            reason="Beta welcome", granted_by=admin.id, external_ref=f"beta-welcome:{user_id}")
    accounts.audit(db, action="beta.reviewed", actor_user_id=admin.id,
                   subject_user_id=user_id, detail={"from": old, "to": new_status, "reason": reason})
    db.flush()
    return row
