"""Application and operator routes; existing audit_events is the admin log."""
from typing import Literal
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, HttpUrl, field_validator
from sqlalchemy import select, func, desc
import accounts
import approval_beta as beta
import entitlements
from api_deps import get_db, require_user, require_admin, require_csrf
from api_security import SafeError
from db import User, Job, CreditGrant, AuditEvent


def feature():
    if not beta.enabled():
        raise SafeError(404, "Not found.")


router = APIRouter(dependencies=[Depends(feature)])


class ApplicationBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    intended_use: str = Field(min_length=10, max_length=2000)
    link: HttpUrl | None = Field(default=None, max_length=2048)

    @field_validator("name", "intended_use", mode="before")
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value


class ReviewBody(BaseModel):
    status: Literal["pending", "approved", "rejected", "suspended"]
    reason: str = Field(min_length=3, max_length=500)
    @field_validator("reason", mode="before")
    @classmethod
    def trim_reason(cls, value):
        return value.strip() if isinstance(value, str) else value


class ControlsBody(BaseModel):
    registration_open: bool
    generation_enabled: bool
    reason: str = Field(min_length=3, max_length=500)
    @field_validator("reason", mode="before")
    @classmethod
    def trim_reason(cls, value):
        return value.strip() if isinstance(value, str) else value


def application_json(row):
    return {"userId": row.user_id, "name": row.name, "intendedUse": row.intended_use,
            "link": row.link, "status": row.status, "counted": row.counted}


@router.get("/api/beta/application")
def mine(user=Depends(require_user), db=Depends(get_db)):
    row = beta.application(db, user.id)
    control = beta.controls(db)
    return {"application": application_json(row) if row else None,
            "registrationOpen": control.registration_open and control.completed < 40,
            "generationEnabled": control.generation_enabled}


@router.post("/api/beta/application", dependencies=[Depends(require_csrf)])
def apply(body: ApplicationBody, user=Depends(require_user), db=Depends(get_db)):
    if not db.scalar(select(beta.GoogleIdentity.subject).where(beta.GoogleIdentity.user_id == user.id)):
        raise SafeError(403, "Sign in with Google to apply.")
    row = beta.submit(db, user, name=body.name, intended_use=body.intended_use,
                      link=str(body.link) if body.link else None)
    db.commit()
    return {"application": application_json(row)}


@router.get("/api/admin/beta/overview")
def overview(admin=Depends(require_admin), db=Depends(get_db)):
    control = beta.controls(db)
    return {"completedRegistrations": control.completed, "registrationLimit": 40,
            "registrationOpen": control.registration_open,
            "generationEnabled": control.generation_enabled,
            "users": db.scalar(select(func.count(User.id))),
            "jobs": db.scalar(select(func.count(Job.id))),
            "pending": db.scalar(select(func.count(beta.BetaApplication.id)).where(beta.BetaApplication.status == "pending"))}


@router.get("/api/admin/beta/applications")
def applications(admin=Depends(require_admin), db=Depends(get_db)):
    return {"applications": [application_json(r) for r in db.scalars(select(beta.BetaApplication).order_by(desc(beta.BetaApplication.created_at)).limit(200))]}


@router.post("/api/admin/beta/applications/{user_id}", dependencies=[Depends(require_csrf)])
def review(user_id: str, body: ReviewBody, admin=Depends(require_admin), db=Depends(get_db)):
    row = beta.review(db, admin, user_id, body.status, body.reason.strip())
    db.commit()
    return {"application": application_json(row)}


@router.post("/api/admin/beta/controls", dependencies=[Depends(require_csrf)])
def controls(body: ControlsBody, admin=Depends(require_admin), db=Depends(get_db)):
    row = beta.controls(db, lock=True)
    if body.registration_open and row.completed >= 40:
        raise SafeError(409, "The first intake has reached 40 registrations.")
    before = {"registrationOpen": row.registration_open, "generationEnabled": row.generation_enabled}
    row.registration_open = body.registration_open
    row.generation_enabled = body.generation_enabled
    accounts.audit(db, action="beta.controls_changed", actor_user_id=admin.id,
        detail={"before": before, "after": body.model_dump()})
    db.commit()
    return {"ok": True}


@router.get("/api/admin/beta/jobs")
def jobs(admin=Depends(require_admin), db=Depends(get_db)):
    from api_beta import _job_json
    return {"jobs": [{**_job_json(j), "userId": j.user_id} for j in db.scalars(select(Job).order_by(desc(Job.created_at)).limit(200))]}


@router.get("/api/admin/beta/credits")
def credits(admin=Depends(require_admin), db=Depends(get_db)):
    return {"grants": [{"id": g.id, "userId": g.user_id, "credits": g.credits,
                       "reason": g.reason, "reference": g.external_ref}
                      for g in db.scalars(select(CreditGrant).order_by(desc(CreditGrant.created_at)).limit(200))]}


@router.get("/api/admin/beta/audit")
def audit(admin=Depends(require_admin), db=Depends(get_db)):
    return {"events": [{"id": r.id, "action": r.action, "actor": r.actor_user_id,
                        "subject": r.subject_user_id, "detail": r.detail,
                        "createdAt": r.occurred_at.isoformat()}
                       for r in db.scalars(select(AuditEvent).order_by(desc(AuditEvent.occurred_at)).limit(200))]}
