"""api_beta.py — the beta product surface.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Scope is private clipping: register by invitation, sign in, provide a file or
an authorised YouTube video, get captioned vertical clips, preview and
download them privately.

Two rules hold throughout:

* **Postgres is the source of truth.** No route consults an in-process dict.
  Restarting the API loses nothing.
* **Owner-scoped reads only.** User resources are loaded through the helpers in
  api_deps, which put the owner in the WHERE clause.

Job creation is the ordered sequence the product depends on: validate the
upload, check limits, reserve credits atomically, create the durable job,
return idempotently. Getting that order wrong either lets a user start work
they cannot pay for, or charges them for work that never started.
"""

import logging
import os

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse, FileResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import desc, func, select
from sqlalchemy.exc import SQLAlchemyError

import accounts
import approval_beta
import recovery_mail
import api_security
import entitlements
import faceless_service
import voice_previews
import ranking_service
import jobqueue
import product_config
import provider_config
import source_urls
import storage
import export_gate
import export_settlement
import render_inputs
import scene_review
import story_draft
import story_style
import text_budget
from api_deps import (clear_session_cookie, current_session, get_db, owned_clip, owned_job,
                      owned_upload, require_admin, require_csrf, require_user,
                      set_session_cookie)
from api_security import SafeError, check_rate_limit, client_ip
from db import (Asset, AssetKind, Job, JobKind, JobStatus,
                TERMINAL_JOB_STATUSES,
                as_aware, utcnow)

log = logging.getLogger("api.beta")

router = APIRouter()

# Streaming chunk for private downloads. Large enough to be efficient, small
# enough that a slow client cannot pin much memory.
_CHUNK = 1024 * 256


# --------------------------------------------------------------------------- #
# request bodies
# --------------------------------------------------------------------------- #

class RegisterBody(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=1024)
    invitation_code: str = Field(min_length=1, max_length=200)


class LoginBody(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=1024)


class TokenBody(BaseModel):
    token: str = Field(min_length=1, max_length=400)


class ResetBody(BaseModel):
    token: str = Field(min_length=1, max_length=400)
    new_password: str = Field(min_length=1, max_length=1024)


class EmailBody(BaseModel):
    email: EmailStr


class InviteBody(BaseModel):
    email: EmailStr
    initial_credits: int = Field(default=0, ge=0, le=100_000)


class CreditResetBody(BaseModel):
    user_id: str
    target_credits: int = Field(default=200, ge=0, le=100_000)
    reason: str = Field(default="beta test reset", max_length=200)


class GrantBody(BaseModel):
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=100)
    user_id: str
    credits: int = Field(gt=0, le=100_000)
    reason: str = Field(min_length=1, max_length=200)


class YoutubeSourceBody(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    acknowledged: bool = False


class FacelessBody(BaseModel):
    topic: str = Field(min_length=1, max_length=400)
    beats: int = Field(default=5, ge=3, le=8)
    voice: str = Field(default="", max_length=40)   # empty = the server default
    # Creative style and content mode. Both fall back server-side rather than
    # rejecting the request: they are a creative menu, not a contract, and a
    # typo in one is not worth refusing a render over.
    style: str = Field(default="", max_length=40)
    content_mode: str = Field(default="realistic", max_length=20)
    # An approved story from the draft table. The script itself is NOT a field
    # here and never will be: it carries the scene checker's requirements, and
    # a client able to send those could send empty ones. The client names a
    # draft it owns; the server reads the story from its own row.
    draft_id: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, max_length=120)


class StoryDraftBody(BaseModel):
    """Write a story, or rewrite one that already exists."""
    topic: str = Field(default="", max_length=400)
    beats: int = Field(default=5, ge=3, le=8)
    style: str = Field(default="", max_length=40)
    content_mode: str = Field(default="realistic", max_length=20)
    # Present = rewrite this draft. Absent = write a new one.
    draft_id: str | None = Field(default=None, max_length=64)
    direction: str = Field(default="", max_length=40)


class StoryBeatEdit(BaseModel):
    index: int = Field(ge=0, le=32)
    narration: str = Field(default="", max_length=story_draft.MAX_BEAT_CHARS)
    visual_intent: str = Field(default="", max_length=120)


class StoryEditBody(BaseModel):
    """What a creator may change.

    Everything absent from this model is server-owned and is read from the
    stored draft: the story context the scene checker judges against, and every
    per-beat retrieval requirement. That omission is deliberate and is the
    security property - see `story_draft.restore`.
    """
    title: str | None = Field(default=None, max_length=200)
    headline: str | None = Field(default=None,
                                 max_length=story_draft.MAX_HEADLINE_CHARS)
    hook: str | None = Field(default=None,
                             max_length=story_draft.MAX_HOOK_CHARS)
    retention_line: str | None = Field(
        default=None, max_length=story_draft.MAX_HEADLINE_CHARS)
    beats: list[StoryBeatEdit] = Field(default_factory=list, max_length=32)


class RankingBody(BaseModel):
    review_before_render: bool = True
    urls: list[str] = Field(min_length=2, max_length=6)
    criterion: str = Field(min_length=1, max_length=200)
    narrate: bool = False
    voice: str | None = Field(default=None, max_length=40)
    idempotency_key: str | None = Field(default=None, max_length=120)


class RankedMomentBody(BaseModel):
    source_index: int = Field(ge=0, le=5)
    best_start: float = Field(ge=0, allow_inf_nan=False)
    best_end: float = Field(gt=0, allow_inf_nan=False)


class RankingReviewBody(BaseModel):
    ranking: list[RankedMomentBody] = Field(min_length=2, max_length=6)


@router.post('/api/ranking/jobs/{job_id}/review')
def approve_ranking(job_id: str, body: RankingReviewBody, user=Depends(require_user),
                    _csrf=Depends(require_csrf), db=Depends(get_db)):
    entitlements._lock_user(db, user.id)
    job = owned_job(db, job_id=job_id, user=user)
    db.refresh(job)
    approval_beta.require_generation(db, user.id, job.id)
    params = job.params or {}
    request_rows = body.model_dump()['ranking']
    if params.get('review_approved') and params.get('review_request') == request_rows:
        return {'job': _job_json(job)}
    if job.kind != JobKind.ranking or job.stage != 'awaiting_review' or job.status != JobStatus.queued or job.cancel_requested_at:
        raise SafeError(409, 'This project is not awaiting a review.')
    original = params.get('review_result') or {}
    sources = {r['source_index']: r for r in original.get('ranking', [])}
    if len(sources) != len(request_rows) or {r['source_index'] for r in request_rows} != set(sources):
        raise SafeError(400, 'Review each source exactly once.')
    selected = []
    for row in request_rows:
        source = sources[row['source_index']]
        if not 0 <= row['best_start'] < row['best_end'] <= source['source_duration'] or row['best_end'] - row['best_start'] > 90:
            raise SafeError(400, 'Each moment must fit its source and last at most 90 seconds.')
        selected.append({**source, **row})
    job.params = {**params, 'review_result': {**original, 'ranking': selected},
                  'review_request': request_rows, 'review_approved': True}
    job.stage = 'queued'
    job.max_attempts = max(job.max_attempts, job.attempt_count + 3)
    accounts.audit(db, action='ranking.review_approved', actor_user_id=user.id,
                   subject_user_id=user.id, object_type='job', object_id=job.id,
                   detail={'selections': request_rows})
    db.commit()
    return {'job': _job_json(job)}


class SceneNoteBody(BaseModel):
    """An operator's note on a decision. Optional, capped, never shown to the
    owner except as a rejection reason."""
    note: str = Field(default="", max_length=300)
    force: bool = False


class SceneReplaceBody(BaseModel):
    # Empty means "search again with what the script asked for". A supplied
    # query is the operator correcting the SEARCH, never the narration - the
    # line the picture has to support is not editable from here.
    query: str = Field(default="", max_length=100)


class SceneProposeBody(BaseModel):
    query: str = Field(default="", max_length=100)


class SceneCommitBody(BaseModel):
    # Server-issued ids are uuid4().hex: exactly 32 lowercase hex characters.
    # Anything else is refused by shape before any lookup, so a forged id
    # cannot probe the offer cache with arbitrary strings.
    candidateId: str = Field(min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")


class ProcessBody(BaseModel):
    upload_id: str
    target_clips: int = Field(default=3, ge=1, le=10)
    clip_min_seconds: int = Field(default=15, ge=5, le=120)
    clip_max_seconds: int = Field(default=45, ge=5, le=180)
    idempotency_key: str | None = Field(default=None, max_length=120)


# --------------------------------------------------------------------------- #
# serialisers — shape the client sees. Internal fields never appear.
# --------------------------------------------------------------------------- #

def _user_json(user):
    return {"id": user.id, "email": user.email, "role": user.role.value,
            "status": user.status.value,
            "emailVerified": user.email_verified_at is not None}


def queue_position(db, job: Job) -> int | None:
    """How many jobs must finish before this one starts, plus itself.

    None once the job is no longer waiting, so the client can tell "not
    queued" from "next up" rather than reading 0 as either.

    The count spans all tenants because the constraint does: MAX_CONCURRENT_JOBS
    is global, so a user waiting behind somebody else's render is waiting
    whether or not we admit it. Only a count crosses the tenant boundary - no
    identity, no job detail - and a queue depth is the one fact a waiting user
    genuinely needs.
    """
    if job.status not in (JobStatus.queued, JobStatus.claimed):
        return None
    ahead = db.execute(
        select(func.count()).select_from(Job).where(
            Job.status.in_((JobStatus.running, JobStatus.claimed)),
            Job.id != job.id)
    ).scalar_one()
    # Ordered by creation, matching the order the worker claims in.
    waiting = db.execute(
        select(func.count()).select_from(Job).where(
            Job.status == JobStatus.queued,
            Job.created_at < job.created_at,
            Job.id != job.id)
    ).scalar_one()
    return int(ahead) + int(waiting) + 1


def _job_json(job: Job, db=None):
    """`db` is optional so the serialiser stays usable where no queue context
    exists; position is simply omitted rather than guessed."""
    position = queue_position(db, job) if db is not None else None
    params = job.params or {}
    script = params.get("script") if isinstance(params.get("script"), dict) else {}
    title = (
        script.get("title")
        or params.get("topic")
        or params.get("title")
        or (job.kind.value.capitalize() + " video" if getattr(job, "kind", None) else "Video generation")
    )
    return {
        "id": job.id,
        "title": title,
        "queuePosition": position,
        "kind": getattr(job, "kind", None).value if getattr(job, "kind", None) else "clip",
        "status": job.status.value,
        "progress": job.progress,
        "review": (job.params or {}).get('review_result') if job.stage == 'awaiting_review' else None,
        "stage": job.stage,
        "createdAt": as_aware(job.created_at).isoformat() if job.created_at else None,
        "finishedAt": as_aware(job.finished_at).isoformat() if job.finished_at else None,
        "attempts": job.attempt_count,
        # error_message is the user-safe field. internal_error is deliberately
        # absent: it holds traces and server paths.
        "error": ({"code": job.error_code, "message": job.error_message}
                  if job.status is JobStatus.failed else None),
        "cancelRequested": job.cancel_requested_at is not None,
    }


# The only attribution fields an owner needs, which are the ones a licence
# requires them to reproduce. Everything else on a provenance entry is
# diagnostics - what the model saw, its confidence, which check failed, how
# many candidates were rejected first - and was being handed to the customer
# wholesale.
_CREDIT_FIELDS = ("beat", "shot", "provider", "author", "license",
                  "license_url", "source_url", "attribution_url", "changes",
                  "media_type", "retrieval_date")


def _public_attribution(meta) -> list:
    """Licensing credits, and nothing about how the clip was judged."""
    return [{field: entry.get(field) for field in _CREDIT_FIELDS
             if entry.get(field) is not None}
            for entry in (meta.get("attribution") or [])]


def _clip_json(clip: Asset, user=None):
    meta = clip.meta if isinstance(clip.meta, dict) else {}
    # A property of the clip AND the viewer: the same export is held from its
    # owner and visible to an operator, which is what keeps a hold
    # diagnosable instead of a dead end.
    is_held = export_gate.held(meta, user)
    return {
        "id": clip.id,
        "jobId": clip.job_id,
        "name": clip.display_name,
        "sizeBytes": clip.size_bytes,
        "durationSeconds": clip.duration_seconds,
        "title": meta.get("title"),
        "score": meta.get("score"),
        "qualityReview": meta.get("qualityReview"),
        "narrated": bool(meta.get("narrated")),
        "voiceCommercialStatus": meta.get("voiceCommercialStatus"),
        # What actually narrated this export, so a review screen shows the
        # voice the listener hears rather than the one that was requested.
        "voice": meta.get("voice"),
        "selectedVoiceLabel": meta.get("selectedVoiceLabel"),
        "narrationProvider": meta.get("narrationProvider"),
        "narration": meta.get("narration") or [],
        "attribution": _public_attribution(meta),
        # Surfaced at last. The pipeline has been recording this per video for
        # some time and no client could see it, so an export with seven
        # unconfirmed scenes looked exactly like one with none.
        # One named state rather than three booleans the client recombines.
        # verified / needs_review / released / rejected.
        "state": export_gate.state(meta),
        "needsSceneReview": export_gate.flagged(meta),
        # A count and a sentence. Deliberately nothing else: which model was
        # used, what it saw, which check failed and what the render spent are
        # facts about how we work, not about this customer's video, and none
        # of them is actionable by the person reading it.
        "unresolvedSceneCount": export_gate.unresolved_count(meta),
        # What the scenes are made of (footage / AI images / title cards), as
        # counts. Lets the interface describe a beta video honestly without
        # exposing how any scene was judged.
        "visuals": export_gate.visual_summary(meta),
        "held": is_held,
        "heldReason": export_gate.explain(meta) if is_held else None,
        "sceneReviewReleasedAt": meta.get(export_gate.RELEASED_AT),
        "sceneReviewRejectedAt": meta.get(export_gate.REJECTED_AT),
        "expiresAt": (as_aware(clip.expires_at).isoformat()
                      if clip.expires_at else None),
        # Deliberately NOT a file URL. Clips are reachable only through the
        # authenticated endpoints below - and while an export is held there is
        # no path at all, so an interface cannot offer a button that 409s.
        "previewPath": None if is_held else f"/api/clips/{clip.id}/preview",
        "downloadPath": None if is_held else f"/api/clips/{clip.id}/download",
    }


# --------------------------------------------------------------------------- #
# config / entitlements
# --------------------------------------------------------------------------- #

@router.get("/api/config")
def get_config(request: Request, db=Depends(get_db)):
    """Public. Advertises only capabilities mounted by the beta router."""
    cookie = request.cookies.get(accounts.SESSION_COOKIE)
    user, _ = accounts.resolve_session(db, cookie_value=cookie)
    return {
        "approvalBetaEnabled": approval_beta.enabled(),
        "googleOAuthEnabled": approval_beta.enabled() and os.environ.get("GOOGLE_OAUTH_ENABLED", "false").lower() == "true",
        "brand": product_config.public_brand(),
        "beta": True,
        "signedIn": user is not None,
        "urlIngestionEnabled": True,
        "youtubeIngestionEnabled": True,
        "billingActive": False,
        "uploadOnly": False,
        "maxUploadBytes": entitlements.BETA_PLAN["max_upload_bytes"],
        "maxSourceSeconds": entitlements.BETA_PLAN["max_source_seconds"],
        "retentionHours": entitlements.BETA_PLAN["retention_hours"],
        "acceptingJobs": jobqueue.accepting_jobs() and (approval_beta.controls(db).generation_enabled if approval_beta.enabled() else True),
        "disabledFeatures": sorted(product_config.BETA_DISABLED_FEATURES),
        "sceneLevelEditingEnabled": scene_review.is_scene_editing_enabled(),
    }


@router.get("/api/entitlements")
def get_entitlements(user=Depends(require_user), db=Depends(get_db)):
    return entitlements.summary(db, user.id)


@router.get("/api/usage")
def get_usage(limit: int = Query(50, ge=1, le=100),
              offset: int = Query(0, ge=0, le=10000),
              user=Depends(require_user), db=Depends(get_db)):
    import usage_ledger
    return {"operations": usage_ledger.history(db, user_id=user.id,
                                               limit=limit, offset=offset),
            "wallet": entitlements.summary(db, user.id)}


# --------------------------------------------------------------------------- #
# auth
# --------------------------------------------------------------------------- #

@router.get("/api/auth/csrf")
def get_csrf(request: Request, db=Depends(get_db)):
    """The SPA reads this once after sign-in and echoes it on every mutation."""
    cookie = request.cookies.get(accounts.SESSION_COOKIE)
    _, row = accounts.resolve_session(db, cookie_value=cookie)
    if row is None:
        raise SafeError(401, "Sign in to continue.", code="unauthenticated")
    return {"csrfToken": accounts.csrf_token_for(row)}


@router.post("/api/auth/register")
def register(body: RegisterBody, request: Request, db=Depends(get_db)):
    if approval_beta.enabled():
        raise SafeError(403, "Apply through Google sign-in.", code="google_required")
    check_rate_limit("register", client_ip(request))
    try:
        user, token = accounts.register(
            db, email=body.email, password=body.password,
            invitation_code=body.invitation_code, ip=client_ip(request))
        db.commit()
    except accounts.RegistrationError as exc:
        db.rollback()
        raise SafeError(400, str(exc), code="registration_failed")

    payload = {"user": _user_json(user), "verificationRequired": True}
    try:
        recovery_mail.deliver(user.email, token, "verify")
    except Exception:
        log.warning("Verification delivery unavailable")
    return payload


@router.post("/api/auth/login")
def login(body: LoginBody, request: Request, response: Response,
          db=Depends(get_db)):
    check_rate_limit("login", client_ip(request))
    try:
        user = accounts.authenticate(db, email=body.email,
                                     password=body.password)
    except accounts.AuthError as exc:
        db.rollback()
        raise SafeError(401, str(exc), code="auth_failed")

    row, token, csrf = accounts.start_session(
        db, user_id=user.id, user_agent=request.headers.get("user-agent"),
        ip=client_ip(request))
    db.commit()

    payload = JSONResponse({"user": _user_json(user), "csrfToken": csrf})
    set_session_cookie(payload, token)
    return payload


@router.post("/api/auth/logout")
def logout(request: Request, user=Depends(require_user),
           _csrf=Depends(require_csrf), db=Depends(get_db)):
    row = getattr(request.state, "session_row", None)
    if row is not None:
        accounts.end_session(db, session_id=row.id)
        db.commit()
    payload = JSONResponse({"ok": True})
    clear_session_cookie(payload)
    return payload


@router.get("/api/auth/me")
def me(user=Depends(require_user), db=Depends(get_db)):
    beta_status = approval_beta.status(db, user) if approval_beta.enabled() else None
    if (approval_beta.enabled() and approval_beta.open_beta()
            and beta_status not in (None, "approved")):
        # Open beta: a pending applicant reading this is approved on arrival.
        # ensure_member leaves rejected/suspended applications alone, and the
        # refreshed status is what the dashboard gates the studio on.
        approval_beta.ensure_member(db, user)
        db.commit()
        beta_status = approval_beta.status(db, user)
    return {"user": {**_user_json(user), "betaStatus": beta_status},
            "entitlements": entitlements.summary(db, user.id),
            "launch": product_config.launch_flags()}


@router.post("/api/auth/verify-email")
def verify_email(body: TokenBody, db=Depends(get_db)):
    user = accounts.verify_email(db, token=body.token)
    db.commit()
    if user is None:
        raise SafeError(400, "That link is not valid or has expired.",
                        code="invalid_token")
    return {"user": _user_json(user)}


@router.post("/api/auth/request-password-reset")
def request_reset(body: EmailBody, request: Request, db=Depends(get_db)):
    check_rate_limit("password_reset", client_ip(request))
    token = accounts.request_password_reset(db, email=body.email)
    db.commit()
    if token:
        try:
            recovery_mail.deliver(str(body.email), token, "reset")
        except Exception:
            log.warning("Recovery delivery unavailable")
    # Identical response whether or not the account exists — the difference is
    # an enumeration oracle.
    payload = {"ok": True}
    return payload


@router.post("/api/auth/reset-password")
def reset_password(body: ResetBody, request: Request, db=Depends(get_db)):
    check_rate_limit("password_reset", client_ip(request))
    try:
        user = accounts.reset_password(db, token=body.token,
                                       new_password=body.new_password)
    except accounts.RegistrationError as exc:
        db.rollback()
        raise SafeError(400, str(exc), code="weak_password")
    db.commit()
    if user is None:
        raise SafeError(400, "That link is not valid or has expired.",
                        code="invalid_token")
    return {"ok": True}


# --------------------------------------------------------------------------- #
# uploads
# --------------------------------------------------------------------------- #

@router.post("/api/sources/youtube")
def create_youtube_source(body: YoutubeSourceBody, request: Request,
                          user=Depends(require_user),
                          _csrf=Depends(require_csrf), db=Depends(get_db)):
    """Create an owner-scoped pointer to one authorised YouTube video.

    The API does not download media. It stores a canonical, YouTube-only URL;
    the separate worker validates metadata, adjusts the credit hold to the
    source duration, and then invokes the retained video pipeline.
    """
    check_rate_limit("youtube_source", user.id)
    if not body.acknowledged:
        raise SafeError(
            400,
            "Confirm that you own this video or have permission to process it.",
            code="rights_confirmation_required")
    try:
        canonical = source_urls.canonical_youtube_url(body.url)
        video_id = source_urls.youtube_video_id(canonical)
    except source_urls.SourceUrlError as exc:
        raise SafeError(400, str(exc), code="unsupported_source")

    asset = Asset(
        user_id=user.id,
        kind=AssetKind.upload,
        storage_key=f"remote-{storage.new_storage_key()}",
        display_name=f"YouTube {video_id}",
        content_type="video/x-youtube-url",
        size_bytes=0,
        completed_at=utcnow(),
        expires_at=utcnow() + _retention(),
        meta={"sourceType": "youtube", "sourceUrl": canonical,
              "videoId": video_id},
    )
    db.add(asset)
    accounts.audit(db, action="youtube_source.created",
                   actor_user_id=user.id, subject_user_id=user.id,
                   object_type="asset", object_id=asset.id,
                   detail={"videoId": video_id}, ip=client_ip(request))
    db.commit()
    return {"uploadId": asset.id, "name": asset.display_name,
            "sizeBytes": 0, "sourceType": "youtube"}

@router.post("/api/uploads")
async def create_upload(request: Request, file: UploadFile = File(...),
                        user=Depends(require_user),
                        _csrf=Depends(require_csrf), db=Depends(get_db)):
    """Authenticated upload straight into private storage.

    The declared Content-Type is treated as a hint; the first bytes decide.
    Size is enforced while streaming, so an oversize body is cut off rather
    than buffered to disk first."""
    check_rate_limit("upload", user.id)

    head = await file.read(64)
    await file.seek(0)

    try:
        content_type = storage.validate_upload(
            filename=file.filename or "",
            content_type=file.content_type,
            size_bytes=max(1, int(request.headers.get("content-length") or 1)),
            head=head)
    except storage.UnsupportedMedia as exc:
        raise SafeError(400, str(exc), code="unsupported_media")

    try:
        entitlements.check_storage(db, user.id)
    except entitlements.LimitExceeded as exc:
        raise SafeError(413, str(exc), code="storage_limit")

    key = storage.new_storage_key()

    async def chunks():
        while True:
            data = await file.read(_CHUNK)
            if not data:
                break
            yield data

    # StorageBackend is sync; drain the async upload through a small buffer.
    buffered = []
    async for chunk in chunks():
        buffered.append(chunk)
    try:
        stored = storage.backend().write_stream(key, buffered, content_type)
    except storage.UnsupportedMedia as exc:
        raise SafeError(413, str(exc), code="upload_too_large")

    asset = Asset(
        user_id=user.id, kind=AssetKind.upload, storage_key=key,
        display_name=storage.safe_display_name(file.filename or ""),
        content_type=content_type, size_bytes=stored.size_bytes,
        completed_at=utcnow(),
        expires_at=utcnow() + _retention())
    db.add(asset)
    accounts.audit(db, action="upload.created", actor_user_id=user.id,
                   subject_user_id=user.id, object_type="asset",
                   object_id=asset.id, ip=client_ip(request))
    db.commit()

    return {"uploadId": asset.id, "name": asset.display_name,
            "sizeBytes": asset.size_bytes}


@router.delete("/api/uploads/{upload_id}")
def delete_upload(upload_id: str, request: Request, user=Depends(require_user),
                  _csrf=Depends(require_csrf), db=Depends(get_db)):
    asset = owned_upload(db, upload_id=upload_id, user=user)
    storage.backend().delete(asset.storage_key)
    asset.deleted_at = utcnow()
    accounts.audit(db, action="upload.deleted", actor_user_id=user.id,
                   subject_user_id=user.id, object_type="asset",
                   object_id=asset.id, ip=client_ip(request))
    db.commit()
    return {"ok": True}


def _retention():
    from datetime import timedelta
    return timedelta(hours=entitlements.BETA_PLAN["retention_hours"])


# --------------------------------------------------------------------------- #
# jobs
# --------------------------------------------------------------------------- #

@router.post("/api/process")
def create_job(body: ProcessBody, request: Request, user=Depends(require_user),
               _csrf=Depends(require_csrf), db=Depends(get_db)):
    """Validate -> check limits -> reserve credits -> create job -> idempotent
    response. The order is the product's correctness guarantee."""
    check_rate_limit("job_create", user.id)

    if not jobqueue.accepting_jobs():
        raise SafeError(503, "New jobs are paused. Try again shortly.",
                        code="intake_paused")

    # 1. the upload must exist AND belong to the caller
    upload = owned_upload(db, upload_id=body.upload_id, user=user)

    # Idempotency first: a replayed request must not re-reserve credits before
    # we notice it is a duplicate.
    if body.idempotency_key:
        existing = db.execute(
            select(Job).where(Job.user_id == user.id,
                              Job.idempotency_key == body.idempotency_key)
        ).scalar_one_or_none()
        if existing is not None:
            return {"job": _job_json(existing), "created": False}

    # 2. account limits
    try:
        entitlements.check_concurrent_jobs(db, user.id)
    except entitlements.LimitExceeded as exc:
        raise SafeError(429, str(exc), code="concurrency_limit")

    # 3+4. reserve then create, in one transaction. If either fails nothing is
    # committed, so a crash here cannot leave a held reservation with no job.
    cost = entitlements.credits_for_duration(upload.duration_seconds)
    try:
        job, created = jobqueue.enqueue(
            db, user_id=user.id, source_asset_id=upload.id,
            idempotency_key=body.idempotency_key,
            params={"targetClips": body.target_clips,
                    "clipMinSeconds": body.clip_min_seconds,
                    "clipMaxSeconds": body.clip_max_seconds})
        entitlements.reserve(db, user_id=user.id, job_id=job.id, credits=cost)
    except entitlements.InsufficientCredits as exc:
        db.rollback()
        raise SafeError(402, f"Not enough credits: this needs {exc.required}, "
                             f"you have {exc.available}.",
                        code="insufficient_credits")

    accounts.audit(db, action="job.created", actor_user_id=user.id,
                   subject_user_id=user.id, object_type="job",
                   object_id=job.id, detail={"credits": cost},
                   ip=client_ip(request))
    db.commit()
    return {"job": _job_json(job), "created": created, "creditsReserved": cost}


@router.get("/api/jobs")
def list_jobs(user=Depends(require_user), db=Depends(get_db), limit: int = 50):
    """Scoped to the caller in the query, not filtered afterwards."""
    rows = db.execute(
        select(Job).where(Job.user_id == user.id)
        .order_by(desc(Job.created_at)).limit(max(1, min(limit, 200)))
    ).scalars().all()
    return {"jobs": [_job_json(j, db) for j in rows]}


@router.get("/api/status/{job_id}")
def job_status(job_id: str, user=Depends(require_user), db=Depends(get_db)):
    job = owned_job(db, job_id=job_id, user=user)
    clips = db.execute(
        select(Asset).where(Asset.job_id == job.id, Asset.user_id == user.id,
                            Asset.kind == AssetKind.clip,
                            Asset.deleted_at.is_(None))
        .order_by(Asset.created_at)
    ).scalars().all()
    return {"job": _job_json(job, db), "clips": [_clip_json(c, user) for c in clips]}


@router.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request, user=Depends(require_user),
               _csrf=Depends(require_csrf), db=Depends(get_db)):
    job = owned_job(db, job_id=job_id, user=user)
    if job.status in TERMINAL_JOB_STATUSES:
        raise SafeError(409, "That job has already finished.",
                        code="already_finished")

    jobqueue.request_cancel(db, job_id=job.id, user_id=user.id)
    # Release exactly once: release_for_job is a no-op on an already-settled
    # reservation, so a double cancel cannot refund twice.
    entitlements.release_for_job(db, job_id=job.id)
    accounts.audit(db, action="job.cancelled", actor_user_id=user.id,
                   subject_user_id=user.id, object_type="job",
                   object_id=job.id, ip=client_ip(request))
    db.commit()
    return {"job": _job_json(db.get(Job, job.id))}


@router.delete("/api/jobs/{job_id}")
def delete_job(job_id: str, request: Request, user=Depends(require_user),
               _csrf=Depends(require_csrf), db=Depends(get_db)):
    """Deletes the job, its clips and their bytes, and records why."""
    job = owned_job(db, job_id=job_id, user=user)
    assets = db.execute(
        select(Asset).where(Asset.job_id == job.id, Asset.user_id == user.id)
    ).scalars().all()

    freed = 0
    for asset in assets:
        if storage.backend().delete(asset.storage_key):
            freed += asset.size_bytes or 0
        asset.deleted_at = utcnow()

    entitlements.release_for_job(db, job_id=job.id)
    accounts.audit(db, action="job.deleted", actor_user_id=user.id,
                   subject_user_id=user.id, object_type="job",
                   object_id=job.id,
                   detail={"assets": len(assets), "bytesFreed": freed},
                   ip=client_ip(request))
    db.delete(job)
    db.commit()
    return {"ok": True, "assetsDeleted": len(assets), "bytesFreed": freed}


# --------------------------------------------------------------------------- #
# faceless video — topic in, narrated short out
# --------------------------------------------------------------------------- #

@router.get("/api/voices/{voice_id}/preview")
def voice_preview(voice_id: str, request: Request, auth=Depends(current_session)):
    """A short fixed sample of one narrator.

    Charges no credits. Choosing a voice from a one-line description is
    guessing, and the only alternative was rendering a whole video to find
    out - which costs credits and minutes, so in practice the catalogue would
    go unused.

    The sample text is fixed and identical for everyone, so the whole
    catalogue is one synthesis per voice ever; every later listen is a file
    read. It holds no customer content, which is why this cache is shared
    while the narration cache is per-user.
    """
    user, _ = auth
    identifier = user.id if user else client_ip(request)
    check_rate_limit("voice_preview", identifier)
    try:
        path = voice_previews.get_or_create(voice_id)
    except voice_previews.PreviewUnavailable as exc:
        code = str(exc)
        raise SafeError(
            503 if code in ("preview_budget_exhausted", "provider_error",
                            "provider_not_configured") else 404,
            {"unknown_voice": "That voice is not in the catalogue.",
             "previews_disabled": "Voice previews are switched off.",
             "preview_budget_exhausted": "Voice previews are temporarily "
                                         "unavailable. The narrators still "
                                         "work for generating videos.",
             "provider_not_configured": "Voice previews are unavailable.",
             }.get(code, "That preview could not be produced."),
            code=code)

    return FileResponse(
        path, media_type="audio/wav",
        headers={"Cache-Control": "private, max-age=86400",
                 "Content-Disposition": 'inline; filename="preview.wav"'})


@router.get("/api/faceless/capability")
def faceless_capability(auth=Depends(current_session)):
    """What this tool can do with the providers currently configured.

    Returned before the user commits, so the UI can say "visuals will be
    placeholder cards" up front rather than explaining it after a credit has
    been spent."""
    return faceless_service.describe_capability()


# --------------------------------------------------------------------------- #
# story drafts — read it and change it before anything is paid for
# --------------------------------------------------------------------------- #
#
# None of these routes reserves a credit, calls a narration provider, fetches
# stock footage or runs a vision check. They spend text tokens and nothing
# else, which is what makes it reasonable to let a creator press "different
# angle" until the story is right.

def _draft_meter(db, user_id):
    """Per-user text-token accounting for a drafting call.

    The same ceiling the render path uses. Drafting is free of credits, not
    free of cost, and this is the thing that stops one account's regenerate
    button emptying the day's shared token pool.
    """
    from sqlalchemy.orm import sessionmaker
    return text_budget.Meter(
        sessionmaker(bind=db.get_bind(), expire_on_commit=False), user_id)


def _story_or_400(work):
    """Turn a drafting failure into something true.

    The first version of this collapsed every exception into "the story writer
    is unavailable". A missing database table then told a creator to try again
    shortly - advice that could never work, for a fault that was ours and not
    the provider's. Three outcomes, because they need three different things
    said and three different things done about them.
    """
    try:
        return work()
    except text_budget.TextBudgetExceeded as exc:
        # A limit, not a fault. Its message names which limit and when it
        # clears; nothing about the provider or the model reaches the client.
        raise SafeError(429, exc.message(), code="text_budget")
    except SQLAlchemyError:
        # Ours. Logged with the traceback because nobody can act on a bare
        # exception name, and reported as ours rather than dressed up as a
        # provider outage.
        log.exception("story draft failed against the database")
        raise SafeError(500, "Something went wrong on our side saving your "
                             "story. This has been logged.",
                        code="story_storage")
    except Exception:
        log.exception("story draft failed")
        raise SafeError(503, "The story writer is unavailable right now. "
                             "Please try again shortly.",
                        code="story_unavailable")


@router.post("/api/faceless/story")
def faceless_story(body: StoryDraftBody, request: Request,
                   user=Depends(require_user), _csrf=Depends(require_csrf),
                   db=Depends(get_db)):
    """Write a story, or rewrite one under a named direction.

    No credits. A creator should be able to read the opening and ask for a
    different one without having bought a video first - that was the whole
    problem with generating the script inside the render.
    """
    check_rate_limit("story_draft", user.id)
    if not provider_config.feature_available("moment_selection"):
        raise SafeError(503, "Story writing is unavailable right now.",
                        code="provider_unavailable")

    meter = _draft_meter(db, user.id)

    if body.draft_id:
        draft = story_draft.load(db, user_id=user.id, draft_id=body.draft_id)
        if draft is None:
            raise SafeError(404, "That story is not available.",
                            code="not_found")
        # The style is the one the draft was made with, not one the rewrite
        # request can change: a "stronger hook" must not silently re-shape a
        # cinematic story into a classic one.
        style = story_style.get(draft.style)
        draft = _story_or_400(lambda: story_draft.regenerate(
            db, draft, style=style, direction=body.direction, meter=meter))
    else:
        topic = faceless_service.clean_topic(body.topic)
        if not topic:
            raise SafeError(400, "Give your video a topic.",
                            code="invalid_request")
        # Explicit, never implicit: the client sends the style it showed the
        # creator, and an unknown one falls back rather than failing.
        style = story_style.get(body.style or story_style.NEW_DRAFT_STYLE)
        draft = _story_or_400(lambda: story_draft.create(
            db, user_id=user.id, topic=topic, beats=body.beats, style=style,
            content_mode=body.content_mode, meter=meter))

    return {"story": story_draft.view(draft, story_style.get(draft.style))}


@router.get("/api/faceless/story/{draft_id}")
def faceless_story_read(draft_id: str, user=Depends(require_user),
                        db=Depends(get_db)):
    draft = story_draft.load(db, user_id=user.id, draft_id=draft_id)
    if draft is None:
        raise SafeError(404, "That story is not available.", code="not_found")
    return {"story": story_draft.view(draft, story_style.get(draft.style))}


@router.patch("/api/faceless/story/{draft_id}")
def faceless_story_edit(draft_id: str, body: StoryEditBody,
                        user=Depends(require_user),
                        _csrf=Depends(require_csrf), db=Depends(get_db)):
    """Take a creator's own edits to the narration.

    Calls no provider at all - this is the one story action that is genuinely
    free - and records which beats changed so the render knows their footage
    was chosen for words nobody is saying any more.
    """
    draft = story_draft.load(db, user_id=user.id, draft_id=draft_id)
    if draft is None:
        raise SafeError(404, "That story is not available.", code="not_found")
    payload = {
        "beats": [{"index": beat.index, "narration": beat.narration,
                   "visualIntent": beat.visual_intent} for beat in body.beats],
    }
    for field, key in (("title", "title"), ("headline", "headline"),
                       ("hook", "hook"), ("retention_line", "retentionLine")):
        value = getattr(body, field)
        if value is not None:
            payload[key] = value
    try:
        draft, _stale = story_draft.apply_edits(
            db, draft, payload, style=story_style.get(draft.style))
    except ValueError as exc:
        raise SafeError(400, str(exc), code="invalid_request")
    return {"story": story_draft.view(draft, story_style.get(draft.style))}


@router.post("/api/faceless/generate")
def faceless_generate(body: FacelessBody, request: Request,
                      user=Depends(require_user), _csrf=Depends(require_csrf),
                      db=Depends(get_db)):
    """Same ordered sequence as clip generation: validate, check limits,
    reserve atomically, create the durable job, respond idempotently.

    The only difference is that there is no source upload to own - the input
    is a topic - so the ownership question is answered by the session alone.
    """
    check_rate_limit("job_create", user.id)

    if not jobqueue.accepting_jobs():
        raise SafeError(503, "New jobs are paused. Try again shortly.",
                        code="intake_paused")

    # An approved story, read from our own table rather than from the request.
    # The client names a draft; if it is not theirs, they get the same answer
    # as if it did not exist.
    draft = approved = stale = None
    if body.draft_id:
        draft = story_draft.load(db, user_id=user.id, draft_id=body.draft_id)
        if draft is None:
            raise SafeError(404, "That story is not available.",
                            code="not_found")
        approved, stale = draft.script, list(draft.stale_beats or [])

    # 1. validate everything that can be rejected before charging
    try:
        clean = faceless_service.validate_request(
            topic=(draft.topic if draft else body.topic),
            beats=body.beats, voice=body.voice,
            # From the draft when there is one. A creator who chose cinematic
            # in the studio and whose client then sent something else would
            # otherwise get a story written in one style rendered in another.
            style=(draft.style if draft else body.style),
            content_mode=(draft.content_mode if draft else body.content_mode),
            script=approved, stale_beats=stale)
    except faceless_service.FacelessError as exc:
        raise SafeError(400, str(exc), code="invalid_request")

    # Idempotency before reservation: a replayed request must not re-reserve.
    if body.idempotency_key:
        existing = db.execute(
            select(Job).where(Job.user_id == user.id,
                              Job.idempotency_key == body.idempotency_key)
        ).scalar_one_or_none()
        if existing is not None:
            return {"job": _job_json(existing), "created": False}

    # 2. account limits
    try:
        entitlements.check_concurrent_jobs(db, user.id)
    except entitlements.LimitExceeded as exc:
        raise SafeError(429, str(exc), code="concurrency_limit")

    # 3+4. reserve and create in one transaction
    cost = faceless_service.credits_for(clean["beats"])
    try:
        job, created = jobqueue.enqueue(
            db, user_id=user.id, kind=JobKind.faceless,
            idempotency_key=body.idempotency_key,
            # The whole validated result, not a hand-picked subset. Listing
            # fields here meant providerVoice - the snapshotted narrator - was
            # silently dropped, and the worker fell back to the operator
            # default while the export reported the wrong voice.
            params=dict(clean))
        entitlements.reserve(db, user_id=user.id, job_id=job.id, credits=cost)
    except entitlements.InsufficientCredits as exc:
        db.rollback()
        raise SafeError(402, f"Not enough credits: this needs {exc.required}, "
                             f"you have {exc.available}.",
                        code="insufficient_credits")

    if draft is not None:
        # Which story became which video. Not a lock: a creator is entitled to
        # render the same story twice, and the idempotency key already stops
        # the double-click that is the real risk.
        draft.job_id = job.id

    accounts.audit(db, action="faceless.created", actor_user_id=user.id,
                   subject_user_id=user.id, object_type="job",
                   object_id=job.id,
                   detail={"credits": cost, "beats": clean["beats"],
                           "style": clean.get("style"),
                           "fromDraft": bool(draft),
                           "editedBeats": len(stale or [])},
                   ip=client_ip(request))
    db.commit()
    return {"job": _job_json(job), "created": created, "creditsReserved": cost}


# --------------------------------------------------------------------------- #
# ranking video — several YouTube sources, one countdown
# --------------------------------------------------------------------------- #

@router.get("/api/ranking/capability")
def ranking_capability(auth=Depends(current_session)):
    """Expose optional narration availability before a user spends credits."""
    return ranking_service.describe_capability()


@router.post("/api/ranking/generate")
def ranking_generate(body: RankingBody, request: Request,
                     user=Depends(require_user), _csrf=Depends(require_csrf),
                     db=Depends(get_db)):
    """Validate -> limits -> reserve -> durable job -> idempotent response.

    Sources are canonicalised through the same YouTube-only validator the clip
    generator uses, so this is not arbitrary URL ingestion: exact host match,
    one video per link, no channels or playlists.
    """
    check_rate_limit("job_create", user.id)

    if not jobqueue.accepting_jobs():
        raise SafeError(503, "New jobs are paused. Try again shortly.",
                        code="intake_paused")

    try:
        clean = ranking_service.validate_request(
            urls=body.urls, criterion=body.criterion,
            narrate=body.narrate, voice=body.voice)
        clean['review_before_render'] = body.review_before_render
    except ranking_service.RankingError as exc:
        raise SafeError(400, str(exc), code="invalid_request")

    if body.idempotency_key:
        existing = db.execute(
            select(Job).where(Job.user_id == user.id,
                              Job.idempotency_key == body.idempotency_key)
        ).scalar_one_or_none()
        if existing is not None:
            return {"job": _job_json(existing), "created": False}

    try:
        entitlements.check_concurrent_jobs(db, user.id)
    except entitlements.LimitExceeded as exc:
        raise SafeError(429, str(exc), code="concurrency_limit")

    cost = ranking_service.credits_for(len(clean["urls"]))
    try:
        job, created = jobqueue.enqueue(
            db, user_id=user.id, kind=JobKind.ranking,
            idempotency_key=body.idempotency_key, params=clean)
        entitlements.reserve(db, user_id=user.id, job_id=job.id, credits=cost)
    except entitlements.InsufficientCredits as exc:
        db.rollback()
        raise SafeError(402, f"Not enough credits: this needs {exc.required}, "
                             f"you have {exc.available}.",
                        code="insufficient_credits")

    accounts.audit(db, action="ranking.created", actor_user_id=user.id,
                   subject_user_id=user.id, object_type="job",
                   object_id=job.id,
                   detail={"credits": cost, "sources": len(clean["urls"])},
                   ip=client_ip(request))
    db.commit()
    return {"job": _job_json(job), "created": created, "creditsReserved": cost}


# --------------------------------------------------------------------------- #
# clips — authenticated, owner-scoped, never a public URL
# --------------------------------------------------------------------------- #

@router.get("/api/clips")
def list_clips(user=Depends(require_user), db=Depends(get_db), limit: int = 100):
    rows = db.execute(
        select(Asset).where(Asset.user_id == user.id,
                            Asset.kind == AssetKind.clip,
                            Asset.deleted_at.is_(None))
        .order_by(desc(Asset.created_at)).limit(max(1, min(limit, 500)))
    ).scalars().all()
    return {"clips": [_clip_json(c, user) for c in rows]}


def _stream_asset(db, *, clip: Asset, user, disposition: str):
    # Checked here rather than only in the two routes, so a future caller
    # cannot reach the bytes by a path that forgot the gate.
    if export_gate.held(clip.meta, user):
        raise SafeError(409, export_gate.explain(clip.meta),
                        code=export_gate.HELD_CODE)
    if clip.expires_at is not None and as_aware(clip.expires_at) <= utcnow():
        raise SafeError(410, "That file has passed its retention window.",
                        code="expired")

    backend = storage.backend()
    if not backend.exists(clip.storage_key):
        raise SafeError(404, "File not found.", code="not_found")

    safe_name = storage.safe_display_name(clip.display_name)
    local_path = backend.local_path(clip.storage_key)
    if local_path and os.path.isfile(local_path):
        from fastapi.responses import FileResponse
        return FileResponse(
            local_path,
            media_type=clip.content_type or "video/mp4",
            filename=safe_name,
            content_disposition_type=disposition,
            headers={
                "Accept-Ranges": "bytes",
                "Content-Type": clip.content_type or "video/mp4",
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    def body():
        with backend.open_stream(clip.storage_key) as fh:
            while True:
                chunk = fh.read(_CHUNK)
                if not chunk:
                    break
                yield chunk

    return StreamingResponse(
        body(), media_type=clip.content_type or "video/mp4",
        headers={
            "Content-Length": str(clip.size_bytes or backend.size(clip.storage_key)),
            "Content-Disposition": f'{disposition}; filename="{safe_name}"',
            # These bytes are one customer's; no shared cache may keep them.
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        })


@router.get("/api/clips/{clip_id}/preview")
def preview_clip(clip_id: str, user=Depends(require_user), db=Depends(get_db)):
    clip = owned_clip(db, clip_id=clip_id, user=user)
    return _stream_asset(db, clip=clip, user=user, disposition="inline")


@router.get("/api/clips/{clip_id}/scenes")
def get_clip_scenes(clip_id: str,
                    user=Depends(require_user),
                    db=Depends(get_db)):
    """Read-only scene manifest for an owner's clip.

    Owner-scoped. Returns safe shot identities, durations, narration,
    visual intent, and authoritative provenance. Diagnostics and credentials
    are never exposed.
    """
    if not scene_review.is_scene_editing_enabled():
        raise SafeError(404, "Not found.", code="not_found")
    check_rate_limit("clip_scenes", user.id)
    clip = owned_clip(db, clip_id=clip_id, user=user)
    return scene_review.manifest(clip)


@router.get("/api/clips/{clip_id}/scenes/{beat}/{shot}/preview")
def preview_clip_scene(clip_id: str,
                       beat: int,
                       shot: int,
                       user=Depends(require_user),
                       db=Depends(get_db)):
    """Owner-scoped read-only preview of a single scene's visual asset.

    Enforces clip ownership. Reuses retained cached footage from STOCK_CACHE
    without any separate media processing pipeline.
    """
    if not scene_review.is_scene_editing_enabled():
        raise SafeError(404, "Not found.", code="not_found")
    check_rate_limit("clip_scenes", user.id)
    clip = owned_clip(db, clip_id=clip_id, user=user)

    saved = render_inputs.load(clip.job_id) if clip.job_id else None
    if not saved or not isinstance(saved.get("shots"), list):
        raise SafeError(404, "Scene preview not available.", code="preview_unavailable")

    target_path = None
    for cand in saved["shots"]:
        cred = cand.get("provenance") or {}
        if int(cred.get("beat") or 0) == beat and int(cred.get("shot") or 1) == shot:
            target_path = cand.get("path")
            break

    if not target_path or not os.path.isfile(target_path):
        raise SafeError(404, "Scene preview file not found.", code="preview_not_found")

    cache_root = os.path.realpath(scene_review.stock_media_cache())
    real_target = os.path.realpath(target_path)
    if not real_target.startswith(cache_root):
        raise SafeError(404, "Scene preview unavailable.", code="preview_forbidden")

    ext = os.path.splitext(real_target)[1].lower()
    media_type = "video/mp4"
    if ext in (".jpg", ".jpeg"):
        media_type = "image/jpeg"
    elif ext == ".png":
        media_type = "image/png"
    elif ext == ".webp":
        media_type = "image/webp"

    from fastapi.responses import FileResponse
    return FileResponse(
        real_target,
        media_type=media_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


# How a scene-replacement refusal maps to HTTP. A single blanket 409 told a
# client nothing it could act on: a missing scene is not a conflict, an expired
# offer is gone rather than contested, and an unavailable checker is the
# server's problem, not the request's.
_REPLACEMENT_STATUS = {
    "feature_disabled": 404,
    "no_such_scene": 404,
    "candidate_expired": 410,
    "candidate_invalid": 409,
    "verification_unavailable": 503,
    "inputs_missing": 409,
    "no_query": 400,
}


def _replacement_error(exc) -> SafeError:
    return SafeError(_REPLACEMENT_STATUS.get(exc.code, 409), str(exc), code=exc.code)


@router.post("/api/clips/{clip_id}/scenes/{beat}/{shot}/replace/propose")
def propose_scene_replace(clip_id: str,
                          beat: int,
                          shot: int,
                          body: SceneProposeBody | None = None,
                          user=Depends(require_user),
                          _csrf=Depends(require_csrf),
                          db=Depends(get_db)):
    """Search and verify stock replacement candidates for one scene.

    Owner-scoped. The requirement footage is judged against comes from the
    server's scene record; the creator's keywords only widen the search. Vision
    spend is capped per request through JobBudget, and propose has its own rate
    bucket because - unlike every other scene route - each call can dispatch
    paid verification.
    """
    if not scene_review.is_scene_editing_enabled():
        raise SafeError(404, "Not found.", code="not_found")
    check_rate_limit("scene_propose", user.id)
    clip = owned_clip(db, clip_id=clip_id, user=user)
    # The search below can run for a minute (stock downloads, Vision calls).
    # Resolving the session already wrote its last-seen time, so the request
    # is holding an open write transaction: on Postgres a lock on this
    # creator's session row, which every other request they make needs, and
    # on SQLite the whole database. Commit it and hand the connection back
    # before searching. `clip` and `user` stay readable: expire_on_commit is off.
    db.commit()
    db.close()

    query = body.query if body else ""
    try:
        return scene_review.propose_scene_replacements(
            clip, beat=beat, shot=shot, query=query, user=user)
    except scene_review.ReplacementUnavailable as exc:
        raise _replacement_error(exc)


@router.get("/api/clips/{clip_id}/scenes/{beat}/{shot}/candidate/{candidate_id}/preview")
def preview_candidate_scene(clip_id: str,
                            beat: int,
                            shot: int,
                            candidate_id: str,
                            user=Depends(require_user),
                            db=Depends(get_db)):
    """Owner-scoped preview of a verified replacement candidate.

    Streams from STOCK_CACHE ensuring candidate belongs to this clip/scene.
    """
    if not scene_review.is_scene_editing_enabled():
        raise SafeError(404, "Not found.", code="not_found")
    check_rate_limit("clip_scenes", user.id)
    clip = owned_clip(db, clip_id=clip_id, user=user)

    # Looked up by user as well as clip and scene: an offer id issued to one
    # account is invisible to every other account even if the id leaked.
    preview_path = scene_review.get_candidate_preview_path(
        clip, beat=beat, shot=shot, candidate_id=candidate_id, user=user)
    if not preview_path or not os.path.isfile(preview_path):
        raise SafeError(404, "Candidate preview unavailable.", code="preview_unavailable")

    ext = os.path.splitext(preview_path)[1].lower()
    media_type = "video/mp4"
    if ext in (".jpg", ".jpeg"):
        media_type = "image/jpeg"
    elif ext == ".png":
        media_type = "image/png"
    elif ext == ".webp":
        media_type = "image/webp"

    from fastapi.responses import FileResponse
    return FileResponse(
        preview_path,
        media_type=media_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/api/clips/{clip_id}/scenes/{beat}/{shot}/replace")
def replace_clip_scene(clip_id: str,
                       beat: int,
                       shot: int,
                       body: SceneCommitBody,
                       user=Depends(require_user),
                       _csrf=Depends(require_csrf),
                       db=Depends(get_db)):
    """Commit a verified stock media replacement decision for one scene.

    Owner-scoped. Validates candidate ID, records decision in clip metadata,
    and writes audit trail. The original video export is preserved intact;
    re-render is deferred to future render phases.
    """
    if not scene_review.is_scene_editing_enabled():
        raise SafeError(404, "Not found.", code="not_found")
    check_rate_limit("clip_scenes", user.id)
    clip = owned_clip(db, clip_id=clip_id, user=user)

    try:
        return scene_review.commit_scene_replacement(
            db, clip, beat=beat, shot=shot,
            candidate_id=body.candidateId, actor=user)
    except scene_review.ReplacementUnavailable as exc:
        raise _replacement_error(exc)


@router.get("/api/clips/{clip_id}/download")
def download_clip(clip_id: str, user=Depends(require_user), db=Depends(get_db)):
    check_rate_limit("download", user.id)
    clip = owned_clip(db, clip_id=clip_id, user=user)
    return _stream_asset(db, clip=clip, user=user, disposition="attachment")


@router.get("/api/clips/{clip_id}/export/fcpxml")
@router.get("/api/clips/{clip_id}/export/premiere")
@router.get("/api/clips/{clip_id}/export/edl")
def export_clip_timeline(clip_id: str, request: Request,
                         user=Depends(require_user), db=Depends(get_db)):
    """Export non-destructive timeline project file (fcpxml, premiere, edl) for NLE editing.

    Auto-Editor inspired feature: brings AI-selected cuts and subtitles directly
    into DaVinci Resolve, Final Cut Pro, or Adobe Premiere Pro.
    """
    import re
    import nle_export
    check_rate_limit("download", user.id)
    clip = owned_clip(db, clip_id=clip_id, user=user)
    if export_gate.held(clip.meta, user):
        raise SafeError(409, export_gate.explain(clip.meta),
                        code=export_gate.HELD_CODE)
    meta = clip.meta or {}

    raw_path = request.url.path.lower()
    if raw_path.endswith("/fcpxml"):
        export_format = "fcpxml"
    elif raw_path.endswith("/premiere"):
        export_format = "premiere"
    else:
        export_format = "edl"

    title = meta.get("video_title_for_youtube_short") or meta.get("title") or f"Clip_{clip_id[:8]}"
    source_path = meta.get("source_video") or meta.get("source_path") or f"{clip.filename or 'clip.mp4'}"

    edl_ranges = meta.get("edl_ranges")
    if not edl_ranges:
        start = float(meta.get("start", 0.0))
        end = float(meta.get("end", start + (clip.duration_seconds or 30.0)))
        edl_ranges = [(start, end)]

    subtitles = meta.get("subtitles") or meta.get("words") or []
    safe_base = re.sub(r"[^A-Za-z0-9_-]", "_", title)[:40]

    if export_format == "fcpxml":
        content = nle_export.generate_fcpxml(
            clip_title=title,
            source_media_path=source_path,
            cut_ranges=edl_ranges,
            subtitles=subtitles,
        )
        media_type = "application/xml"
        filename = f"{safe_base}_davinci.fcpxml"
    elif export_format == "premiere":
        content = nle_export.generate_premiere_xml(
            clip_title=title,
            source_media_path=source_path,
            cut_ranges=edl_ranges,
            subtitles=subtitles,
        )
        media_type = "application/xml"
        filename = f"{safe_base}_premiere.xml"
    else:
        content = nle_export.generate_edl(
            clip_title=title,
            cut_ranges=edl_ranges
        )
        media_type = "text/plain"
        filename = f"{safe_base}.edl"

    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        }
    )


@router.post("/api/clips/{clip_id}/release")
def release_own_clip(clip_id: str, request: Request,
                     user=Depends(require_user), _csrf=Depends(require_csrf),
                     db=Depends(get_db)):
    """Take your own held export, unverified scenes and all.

    A held video used to need an operator, and with one operator and no queue
    that meant a creator's video sat still. An approved account can now decide
    for itself.

    Deliberately NOT the admin route with the check removed, and deliberately
    not admin role for everyone. Those endpoints list every account's held
    clips and every diagnostic behind them - which model saw what, which check
    failed, what the render spent - and the admin surface they sit on also
    grants credits, edits accounts and opens registration. This is scoped to
    one thing: the caller's own clip, released by the caller.

    What is NOT relaxed:
      * ownership - `owned_clip` is the lookup, so another account's clip is
        a 404 rather than a decision;
      * approval - the same gate that governs generating;
      * settlement - the identical `export_settlement.release`, so credits are
        charged exactly once and the idempotency holds;
      * the record - the video is stamped as self-released with the number of
        scenes nobody checked, and that stays in provenance. A creator may
        decide to publish an unverified video. Nobody gets to decide it was
        verified.
    """
    approval_beta.require_generation(db, user.id)
    clip = owned_clip(db, clip_id=clip_id, user=user)
    meta = clip.meta if isinstance(clip.meta, dict) else {}
    state = export_gate.state(meta)
    if state != export_gate.NEEDS_REVIEW:
        raise SafeError(409, "This video is not waiting on a review.",
                        code="not_held")

    unresolved = export_gate.unresolved_count(meta)
    try:
        outcome = export_settlement.release(db, clip, user)
    except export_settlement.SettlementConflict as exc:
        raise SafeError(409, str(exc), code=exc.code)

    # Stamped on the clip, not only in the audit log, because this is a fact
    # about the video that outlives the decision: anyone reading its record
    # later must be able to see that these scenes were never checked.
    #
    # Copied BEFORE anything is added. Mutating `clip.meta` in place and then
    # assigning it back is a no-op: the value SQLAlchemy compares against is
    # the same object, so it sees an unchanged attribute and writes nothing.
    stamped = dict(clip.meta if isinstance(clip.meta, dict) else {})
    stamped["selfReleased"] = True
    stamped["selfReleasedUnverifiedScenes"] = unresolved
    clip.meta = stamped

    accounts.audit(db, action="clip.self_released", actor_user_id=user.id,
                   subject_user_id=user.id, object_type="asset",
                   object_id=clip.id,
                   detail={"unresolvedScenes": unresolved,
                           "changed": outcome["changed"]},
                   ip=client_ip(request))
    db.commit()
    return {"clip": _clip_json(clip, user), "settlement": outcome,
            "unverifiedScenes": unresolved}


# --------------------------------------------------------------------------- #
# admin
# --------------------------------------------------------------------------- #

@router.get("/api/admin/clips/held")
def held_clips(admin=Depends(require_admin), db=Depends(get_db)):
    """Exports waiting on a scene review, oldest first.

    The queue this gate creates. A hold with nowhere to see it is just a
    customer whose video never arrived, so the operator surface ships in the
    same change as the hold.
    """
    rows = db.execute(
        select(Asset).where(Asset.kind == AssetKind.clip)
        .order_by(Asset.created_at.asc()).limit(200)).scalars().all()
    # Genuine holds only. With holds off, a flagged export whose charge is
    # already committed has been delivered and paid for: it is counted, so the
    # operator knows unchecked videos exist, but it is not an actionable row.
    states = {row.id: export_settlement.commercial_state(db, row) for row in rows}
    waiting = [row for row in rows if states[row.id] == export_gate.NEEDS_REVIEW]
    return {"clips": [_admin_clip_json(db, row) for row in waiting],
            "deliveredUnchecked": sum(1 for value in states.values()
                                      if value == export_gate.DELIVERED_UNCHECKED)}


def _admin_clip_json(db, clip: Asset) -> dict:
    """Everything an operator needs to decide, and nothing an owner sees.

    The diagnostics live only here. What the model saw, which check failed,
    how many candidates were rejected first, what the render spent - all of it
    is a fact about how we work, not about the customer's video.
    """
    meta = clip.meta if isinstance(clip.meta, dict) else {}
    return {
        "id": clip.id,
        "jobId": clip.job_id,
        "userId": clip.user_id,
        "name": clip.display_name,
        "title": meta.get("title"),
        # needs_review / delivered_unchecked / released / rejected / verified.
        # The operator view includes the money, so a delivered-and-charged
        # export is never presented as a hold.
        "state": export_settlement.commercial_state(db, clip),
        "unresolvedSceneCount": export_gate.unresolved_count(meta),
        "unresolvedScenes": meta.get("unresolvedScenes") or [],
        "attribution": meta.get("attribution") or [],
        "renderBudget": meta.get("renderBudget"),
        "sceneDecisions": scene_review.decisions(meta),
        "outstandingScenes": scene_review.outstanding(meta),
        "canRelease": scene_review.all_resolved(meta),
        "canReplace": render_inputs.available(clip.job_id),
        # What the money is doing. A held export must be RESERVED here, never
        # committed: that is the whole point of deferring the charge.
        "reservation": export_settlement.reservation_state(db, clip.job_id),
        "releasedAt": meta.get(export_gate.RELEASED_AT),
        "rejectedAt": meta.get(export_gate.REJECTED_AT),
        "rejectedReason": meta.get(export_gate.REJECTED_REASON),
        "createdAt": as_aware(clip.created_at).isoformat() if clip.created_at else None,
    }


def _admin_clip(db, clip_id: str) -> Asset:
    """Deliberately not owner-scoped: the point is that somebody other than
    the owner decides."""
    clip = db.scalar(select(Asset).where(Asset.id == clip_id,
                                         Asset.kind == AssetKind.clip))
    if clip is None:
        raise SafeError(404, "Not found.", code="not_found")
    return clip


@router.get("/api/admin/clips/{clip_id}/review")
def review_detail(clip_id: str, admin=Depends(require_admin), db=Depends(get_db)):
    """One export's full scene review, shot by shot."""
    clip = _admin_clip(db, clip_id)
    return {"clip": _admin_clip_json(db, clip),
            "shots": scene_review.shots(clip.meta)}


@router.post("/api/admin/clips/{clip_id}/scenes/{beat}/{shot}/accept")
def accept_scene(clip_id: str, beat: int, shot: int, body: SceneNoteBody,
                 admin=Depends(require_admin), _csrf=Depends(require_csrf),
                 db=Depends(get_db)):
    """Record that a human looked at one flagged scene and it is fine.

    The verifier is not always right - it rejected a clip whose own recorded
    reason described a match - so an operator overruling it is a legitimate
    outcome, provided it is recorded as an override rather than as a pass.
    """
    clip = _admin_clip(db, clip_id)
    clip.meta = scene_review.accept(clip.meta, beat=beat, shot=shot,
                                    actor=admin, note=body.note)
    accounts.audit(db, action="clip.scene_accepted", actor_user_id=admin.id,
                   subject_user_id=clip.user_id, object_type="asset",
                   object_id=clip.id, detail={"beat": beat, "shot": shot})
    db.commit()
    return {"clip": _admin_clip_json(db, clip),
            "shots": scene_review.shots(clip.meta)}


@router.post("/api/admin/clips/{clip_id}/scenes/{beat}/{shot}/replace")
def replace_scene(clip_id: str, beat: int, shot: int, body: SceneReplaceBody,
                  admin=Depends(require_admin), _csrf=Depends(require_csrf),
                  db=Depends(get_db)):
    """Search again for one scene, through the real pipeline.

    The same `stock_media.fetch` and the same `scene_vision.verify` a render
    uses - a replacement that skipped verification would be a way to launder
    unchecked footage past the gate that exists to catch it.
    """
    clip = _admin_clip(db, clip_id)
    try:
        outcome = scene_review.replace_scene(
            clip, beat=beat, shot=shot, query=body.query, actor=admin)
    except scene_review.ReplacementUnavailable as exc:
        raise SafeError(409, str(exc), code=exc.code)
    accounts.audit(db, action="clip.scene_replaced", actor_user_id=admin.id,
                   subject_user_id=clip.user_id, object_type="asset",
                   object_id=clip.id,
                   detail={"beat": beat, "shot": shot,
                           "verified": outcome.get("verified"),
                           "query": outcome.get("query")})
    db.commit()
    return {"result": outcome, "clip": _admin_clip_json(db, clip),
            "shots": scene_review.shots(clip.meta)}


@router.post("/api/admin/clips/{clip_id}/rerender")
def rerender_clip(clip_id: str, admin=Depends(require_admin),
                  _csrf=Depends(require_csrf), db=Depends(get_db)):
    """Rebuild the video with the replacement footage in it.

    Without this a "replacement" changes a record and not the picture, and the
    operator would be releasing the same wrong clip with a note attached.
    Narration is reused from the retained inputs, so no new provider spend and
    no change to what the video says.
    """
    clip = _admin_clip(db, clip_id)
    try:
        result = scene_review.rerender(db, clip, actor=admin)
    except scene_review.ReplacementUnavailable as exc:
        raise SafeError(409, str(exc), code=exc.code)
    accounts.audit(db, action="clip.rerendered", actor_user_id=admin.id,
                   subject_user_id=clip.user_id, object_type="asset",
                   object_id=clip.id, detail={"replaced": result.get("replaced")})
    db.commit()
    return {"result": result, "clip": _admin_clip_json(db, clip)}


@router.post("/api/admin/clips/{clip_id}/release")
def release_clip(clip_id: str, body: SceneNoteBody | None = None,
                 admin=Depends(require_admin),
                 _csrf=Depends(require_csrf), db=Depends(get_db)):
    """Let one reviewed export through, and charge for it exactly once.

    Refused while any flagged scene is still outstanding: releasing without
    looking would make the gate a speed bump. Force is available and audited,
    because an operator who has decided is allowed to decide.
    """
    clip = _admin_clip(db, clip_id)
    force = bool(body and body.force)
    if not scene_review.all_resolved(clip.meta) and not force:
        raise SafeError(
            409, f"{len(scene_review.outstanding(clip.meta))} scene(s) still "
                 f"need a decision. Accept or replace them, or force.",
            code="scenes_outstanding")
    try:
        outcome = export_settlement.release(db, clip, admin)
    except export_settlement.SettlementConflict as exc:
        raise SafeError(409, str(exc), code=exc.code)
    accounts.audit(db, action="clip.scene_review_released",
                   actor_user_id=admin.id, subject_user_id=clip.user_id,
                   object_type="asset", object_id=clip.id,
                   detail={"unresolvedScenes":
                           export_gate.unresolved_count(clip.meta),
                           "forced": force, "changed": outcome["changed"]})
    db.commit()
    return {"clip": _admin_clip_json(db, clip), "settlement": outcome}


@router.post("/api/admin/clips/{clip_id}/reject")
def reject_clip(clip_id: str, body: SceneNoteBody, admin=Depends(require_admin),
                _csrf=Depends(require_csrf), db=Depends(get_db)):
    """Refuse an export. The owner does not get it and is refunded in full."""
    clip = _admin_clip(db, clip_id)
    try:
        outcome = export_settlement.reject(db, clip, admin,
                                           reason=body.note or "")
    except export_settlement.SettlementConflict as exc:
        raise SafeError(409, str(exc), code=exc.code)
    accounts.audit(db, action="clip.scene_review_rejected",
                   actor_user_id=admin.id, subject_user_id=clip.user_id,
                   object_type="asset", object_id=clip.id,
                   detail={"reason": body.note or "", "changed": outcome["changed"]})
    db.commit()
    return {"clip": _admin_clip_json(db, clip), "settlement": outcome}


@router.post("/api/admin/invitations")
def create_invitation(body: InviteBody, request: Request,
                      admin=Depends(require_admin), _csrf=Depends(require_csrf),
                      db=Depends(get_db)):
    invitation, code = accounts.create_invitation(
        db, email=body.email, invited_by=admin.id,
        initial_credits=body.initial_credits)
    db.commit()
    # Shown once. Nothing stores the plaintext.
    return {"invitationId": invitation.id, "email": invitation.email_normalised,
            "code": code,
            "expiresAt": as_aware(invitation.expires_at).isoformat()}


@router.get("/api/admin/invitations")
def list_invitations(admin=Depends(require_admin), db=Depends(get_db)):
    from db import Invitation
    rows = db.execute(
        select(Invitation).order_by(desc(Invitation.created_at)).limit(200)
    ).scalars().all()
    return {"invitations": [{
        "id": i.id, "email": i.email_normalised,
        "redeemed": i.redeemed_at is not None,
        "revoked": i.revoked_at is not None,
        "initialCredits": i.initial_credits,
        "expiresAt": as_aware(i.expires_at).isoformat(),
    } for i in rows]}


@router.delete("/api/admin/invitations/{invitation_id}")
def revoke_invitation(invitation_id: str, admin=Depends(require_admin),
                      _csrf=Depends(require_csrf), db=Depends(get_db)):
    ok = accounts.revoke_invitation(db, invitation_id=invitation_id,
                                    actor_user_id=admin.id)
    db.commit()
    if not ok:
        raise SafeError(404, "Invitation not found.", code="not_found")
    return {"ok": True}


@router.post("/api/admin/credits/grant")
def grant_credits(body: GrantBody, admin=Depends(require_admin),
                  _csrf=Depends(require_csrf), db=Depends(get_db)):
    if approval_beta.enabled() and not body.idempotency_key:
        raise SafeError(400, "A transaction reference is required.")
    entitlements.grant_credits(db, user_id=body.user_id, credits=body.credits,
                               reason=body.reason, granted_by=admin.id,
                               external_ref=f"admin:{admin.id}:{body.idempotency_key}" if body.idempotency_key else None)
    accounts.audit(db, action="credits.granted", actor_user_id=admin.id,
                   subject_user_id=body.user_id,
                   detail={"credits": body.credits, "reason": body.reason})
    db.commit()
    return {"ok": True, "balance": entitlements.balance(db, body.user_id)}


@router.post("/api/admin/credits/reset")
def reset_credits(body: CreditResetBody, admin=Depends(require_admin),
                  _csrf=Depends(require_csrf), db=Depends(get_db)):
    """Make a test account usable again in one action.

    Releases holds left behind by jobs that will never finish, then tops the
    balance up to the target. Only grants, never revokes: usage history is
    what a future invoice is built from.
    """
    try:
        result = entitlements.reset_account(
            db, user_id=body.user_id, target_credits=body.target_credits,
            reason=body.reason, granted_by=admin.id)
    except ValueError:
        raise SafeError(404, "Account not found.", code="not_found")
    accounts.audit(db, action="credits.reset", actor_user_id=admin.id,
                   subject_user_id=body.user_id, detail=result)
    db.commit()
    return result


@router.post("/api/admin/credits/reset-self")
def reset_own_credits(request: Request, admin=Depends(require_admin),
                      _csrf=Depends(require_csrf), db=Depends(get_db)):
    """The one-click version for the operator's own account.

    Same operation scoped to the caller, so the premium interface can offer a
    button without the operator pasting their own user id.
    """
    result = entitlements.reset_account(
        db, user_id=admin.id, target_credits=200,
        reason="operator self reset", granted_by=admin.id)
    accounts.audit(db, action="credits.reset_self", actor_user_id=admin.id,
                   subject_user_id=admin.id, detail=result,
                   ip=client_ip(request))
    db.commit()
    return result


@router.get("/api/admin/users")
def list_users(admin=Depends(require_admin), db=Depends(get_db)):
    from db import User
    rows = db.execute(select(User).order_by(desc(User.created_at)).limit(200)
                      ).scalars().all()
    return {"users": [{**_user_json(u),
                       "betaStatus": approval_beta.status(db, u) if approval_beta.enabled() else None,
                       "credits": entitlements.balance(db, u.id)} for u in rows]}


@router.get("/api/admin/providers")
def provider_status(admin=Depends(require_admin)):
    """Which providers are wired up, for an operator.

    Presence and a truncated fingerprint only — never a value. The fingerprint
    lets an operator confirm two environments hold the *same* key without
    either of them printing it. Admin-only and absent from /api/config: which
    providers an operator has configured is not a customer's business.
    """
    return provider_config.status()


@router.get("/api/admin/kill-switch")
def get_kill_switch(admin=Depends(require_admin), db=Depends(get_db)):
    return {"acceptingJobs": jobqueue.accepting_jobs() and (approval_beta.controls(db).generation_enabled if approval_beta.enabled() else True)}


@router.post("/api/admin/kill-switch")
def set_kill_switch(accepting: bool = Form(...), admin=Depends(require_admin),
                    _csrf=Depends(require_csrf), db=Depends(get_db)):
    if approval_beta.enabled():
        control = approval_beta.controls(db, lock=True)
        control.generation_enabled = accepting
        accounts.audit(db, action="beta.generation_changed", actor_user_id=admin.id,
                       detail={"generationEnabled": accepting})
        db.commit()
        return {"acceptingJobs": accepting}
    os.environ["ACCEPT_NEW_JOBS"] = "true" if accepting else "false"
    return {"acceptingJobs": jobqueue.accepting_jobs()}
