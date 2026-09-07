"""api_deps.py — request-scoped auth, CSRF and owner-scoped lookups.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

THE OWNERSHIP RULE
------------------
Every user-owned resource is fetched with the owner in the WHERE clause:

    select(Job).where(Job.id == job_id, Job.user_id == user.id)

never "load by id, then compare `row.user_id`". The difference matters. The
check-after-load shape puts another tenant's row in memory, and every future
edit to that function is one early `return row` away from leaking it. Putting
the owner in the query makes the safe version the only version — a wrong id
and a wrong owner are the same outcome: not found.

Helpers below are the *only* sanctioned way to load a Job, Asset or Session
belonging to a caller. If you need a new one, follow the same shape.
"""

from fastapi import Depends, Request, Response
from sqlalchemy import select

import accounts
import api_security
from api_security import SafeError
from db import Asset, AssetKind, Job, SessionLocal, User

# Mutating verbs need CSRF when the caller is authenticated by cookie.
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


# --------------------------------------------------------------------------- #
# database session
# --------------------------------------------------------------------------- #

def get_db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


# --------------------------------------------------------------------------- #
# authentication
# --------------------------------------------------------------------------- #

def current_session(request: Request, db=Depends(get_db)):
    """(User, SessionRow) or (None, None). Does not raise — for endpoints that
    behave differently rather than refusing when signed out."""
    cookie = request.cookies.get(accounts.SESSION_COOKIE)
    user, row = accounts.resolve_session(db, cookie_value=cookie)
    return user, row


def require_user(request: Request, db=Depends(get_db)) -> User:
    """Signed-in user, or 401. Attaches the session row to request.state so a
    later CSRF check does not have to resolve the cookie a second time."""
    cookie = request.cookies.get(accounts.SESSION_COOKIE)
    user, row = accounts.resolve_session(db, cookie_value=cookie)
    if user is None:
        raise SafeError(401, "Sign in to continue.", code="unauthenticated")
    request.state.session_row = row
    request.state.user_id = user.id
    return user


def require_admin(request: Request, db=Depends(get_db)) -> User:
    user = require_user(request, db)
    if not accounts.is_admin(user):
        # 404-shaped message: an admin surface should not confirm it exists.
        raise SafeError(403, "Not permitted.", code="forbidden")
    import approval_beta
    if approval_beta.enabled() and approval_beta.status(db, user) != "approved":
        raise SafeError(403, "Not permitted.", code="forbidden")
    return user


def require_csrf(request: Request, db=Depends(get_db)) -> None:
    """Double-submit check for cookie-authenticated mutations.

    Only cookie auth is vulnerable: a bearer token is not attached by the
    browser automatically, so a cross-site form cannot forge one."""
    if request.method not in _UNSAFE_METHODS:
        return
    cookie = request.cookies.get(accounts.SESSION_COOKIE)
    if not cookie:
        return                      # unauthenticated; the route's own auth decides
    _, row = accounts.resolve_session(db, cookie_value=cookie)
    if row is None:
        return
    supplied = request.headers.get("X-CSRF-Token")
    if not accounts.check_csrf(row, supplied):
        raise SafeError(403, "Invalid or missing CSRF token.",
                        code="csrf_failed")


# --------------------------------------------------------------------------- #
# owner-scoped lookups — the only sanctioned way to load user resources
# --------------------------------------------------------------------------- #

def owned_job(db, *, job_id: str, user: User) -> Job:
    """Owner is part of the query. A job belonging to someone else is not
    'forbidden', it is *not found* — refusing differently would confirm the id
    exists and leak the shape of another tenant's account."""
    job = db.execute(
        select(Job).where(Job.id == job_id, Job.user_id == user.id)
    ).scalar_one_or_none()
    if job is None:
        raise SafeError(404, "Job not found.", code="not_found")
    return job


def owned_asset(db, *, asset_id: str, user: User,
                kind: AssetKind | None = None) -> Asset:
    conditions = [Asset.id == asset_id, Asset.user_id == user.id,
                  Asset.deleted_at.is_(None)]
    if kind is not None:
        conditions.append(Asset.kind == kind)
    asset = db.execute(select(Asset).where(*conditions)).scalar_one_or_none()
    if asset is None:
        raise SafeError(404, "File not found.", code="not_found")
    return asset


def owned_clip(db, *, clip_id: str, user: User) -> Asset:
    return owned_asset(db, asset_id=clip_id, user=user, kind=AssetKind.clip)


def owned_upload(db, *, upload_id: str, user: User) -> Asset:
    return owned_asset(db, asset_id=upload_id, user=user, kind=AssetKind.upload)


# --------------------------------------------------------------------------- #
# cookies
# --------------------------------------------------------------------------- #

def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(accounts.SESSION_COOKIE, token,
                        max_age=int(accounts.SESSION_TTL.total_seconds()),
                        **api_security.session_cookie_kwargs())


def clear_session_cookie(response: Response) -> None:
    kwargs = api_security.session_cookie_kwargs()
    response.delete_cookie(accounts.SESSION_COOKIE, path=kwargs["path"],
                           samesite=kwargs["samesite"],
                           secure=kwargs["secure"], httponly=kwargs["httponly"])
