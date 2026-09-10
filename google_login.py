"""Google authorization-code sign-in with state, nonce and PKCE."""
import base64
import logging
import hashlib
import hmac
import os
from datetime import timedelta
from urllib.parse import urlencode, urlsplit
import httpx
from google.oauth2 import id_token
from google.auth.transport.requests import Request as GoogleRequest
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
import accounts
import approval_beta as beta
import api_security
from job_errors import redact
from api_deps import get_db, set_session_cookie
from api_security import SafeError, check_rate_limit, client_ip
from db import User, UserStatus, utcnow

router = APIRouter()
log = logging.getLogger("google_login")
COOKIE = "google_state"

# What the callback may tell the browser. Static codes, never a provider
# response and never an exception - the interface turns each one into a
# sentence.
#
# The callback is a TOP-LEVEL NAVIGATION, not a fetch. Raising a JSON error
# here left the browser sitting on a blank page: the app had gone, the JSON was
# not rendered, and a sign-in that had merely timed out looked like a dead site
# with nothing to click. Every exit from this route is now a redirect back into
# the app carrying one of these.
SIGNIN_CODES = {
    "expired": "That sign-in took too long. Please try again.",
    "unverified": "Google sign-in could not be verified. Please try again.",
    "email_exists": "This email already has an account. Sign in with your "
                    "password instead.",
    "closed": "The beta is not taking new accounts right now.",
    "unavailable": "This account is not available.",
    "retry": "Something interrupted that sign-in. Please try again.",
}


def _bounce(code: str):
    """Back to the app, with a reason it can show.

    The reason is a code we chose, not anything the provider said: a sign-in
    error must not narrate the server's internals to an anonymous caller. The
    detail an operator needs goes to the log instead.
    """
    response = RedirectResponse(
        f"/?signin={code if code in SIGNIN_CODES else 'retry'}",
        status_code=303)
    # The half-finished attempt's cookie goes with it, so the next try starts
    # clean rather than replaying a state that is already spent.
    response.delete_cookie(COOKIE, path="/api/auth/google")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def settings():
    if not beta.enabled() or os.environ.get("GOOGLE_OAUTH_ENABLED", "false").lower() != "true":
        raise SafeError(404, "Not found.")
    values = [os.environ.get(k, "").strip() for k in
              ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REDIRECT_URI")]
    url = urlsplit(values[2])
    if not all(values) or url.path != "/api/auth/google/callback" or url.query or url.fragment or url.username or (
        url.scheme != "https" and not (not api_security.IS_PRODUCTION and url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1"))):
        raise SafeError(503, "Google sign-in is not configured.")
    return values


@router.get("/api/auth/google/start")
def start(request: Request, db=Depends(get_db)):
    client, _, redirect = settings()
    check_rate_limit("login", client_ip(request))
    state, nonce, verifier = (accounts.new_secret() for _ in range(3))
    db.add(beta.OAuthAttempt(state_hash=accounts.hash_secret(state), nonce=nonce,
        verifier=verifier, expires_at=utcnow() + timedelta(minutes=10)))
    db.commit()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    response = RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": client, "redirect_uri": redirect, "response_type": "code",
        "scope": "openid email profile", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256"}), status_code=303)
    response.set_cookie(COOKIE, state, max_age=600, httponly=True,
        secure=urlsplit(redirect).scheme == "https", samesite="lax", path="/api/auth/google")
    response.headers["Cache-Control"] = "no-store"
    return response


# Google signs the id_token against its own clock. This host is a WSL2 VM,
# which drifts whenever Windows suspends it - measured 4s behind Google while
# debugging a sign-in that failed for exactly this reason. google-auth defaults
# to clock_skew_in_seconds=0, so a host even one second behind rejects every
# token as "used too early". Sixty seconds is the tolerance Google's own
# samples use; it is not a security decision of any weight, because the token
# is single-use and checked against nonce, audience and issuer besides.
CLOCK_SKEW_SECONDS = 60


def verify_identity(encoded, client, nonce):
    claims = id_token.verify_oauth2_token(
        encoded, GoogleRequest(), client,
        clock_skew_in_seconds=CLOCK_SKEW_SECONDS)
    if claims.get("iss") not in ("accounts.google.com", "https://accounts.google.com") or claims.get("email_verified") is not True or not claims.get("sub") or not claims.get("email") or not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
        raise ValueError("invalid identity")
    if claims.get("azp", client) != client:
        raise ValueError("invalid authorized party")
    return claims


@router.get("/api/auth/google/callback")
def callback(request: Request, state: str = "", code: str = "", db=Depends(get_db)):
    client, secret, redirect = settings()
    check_rate_limit("login", client_ip(request))
    if not state or len(state) > 200 or not hmac.compare_digest(state, request.cookies.get(COOKIE, "")):
        return _bounce("expired")
    key = accounts.hash_secret(state)
    consumed = db.execute(update(beta.OAuthAttempt).where(
        beta.OAuthAttempt.state_hash == key, beta.OAuthAttempt.used.is_(False),
        beta.OAuthAttempt.expires_at > utcnow()).values(used=True)).rowcount
    attempt = db.get(beta.OAuthAttempt, key)
    db.commit()
    if not consumed or not code or len(code) > 4096:
        # Expired, already spent, or missing a code. All three are the same
        # thing to the person waiting: start again. The attempt row says which
        # for an operator reading the table.
        log.info("google sign-in not consumable: consumed=%s code=%s",
                 bool(consumed), bool(code))
        return _bounce("expired")
    try:
        result = httpx.post("https://oauth2.googleapis.com/token", data={
            "client_id": client, "client_secret": secret, "code": code,
            "redirect_uri": redirect, "grant_type": "authorization_code",
            "code_verifier": attempt.verifier}, timeout=15)
        result.raise_for_status()
        claims = verify_identity(result.json()["id_token"], client, attempt.nonce)
    except Exception as exc:
        # The user-facing message stays deliberately vague - a sign-in error
        # should not narrate the server's internals to an anonymous caller.
        # But swallowing the reason entirely made a real production failure
        # undiagnosable: the journal showed a 400 and nothing else, and the
        # cause (clock skew) was invisible. Log the type and message for the
        # operator; redact so a provider response cannot carry a secret into
        # the log.
        log.warning("google sign-in verification failed: %s: %s",
                    type(exc).__name__, redact(str(exc))[:300])
        return _bounce("unverified")
    identity = db.get(beta.GoogleIdentity, claims["sub"])
    if identity:
        user = db.get(User, identity.user_id)
    else:
        email = accounts.normalise_email(claims["email"])
        # No email-based auto-linking, especially for an existing owner/admin.
        if db.scalar(select(User.id).where(User.email_normalised == email)):
            return _bounce("email_exists")
        launch_open = beta.enabled() and beta.open_beta()
        if not beta.controls(db).registration_open and not launch_open:
            return _bounce("closed")
        user = User(email=email, email_normalised=email,
            password_hash=accounts.hash_password(accounts.new_secret(48)),
            status=UserStatus.active, email_verified_at=utcnow())
        db.add(user)
        db.flush()
        db.add(beta.GoogleIdentity(subject=claims["sub"], user_id=user.id))
    if user is None or user.status != UserStatus.active:
        return _bounce("unavailable")
    if beta.enabled() and beta.open_beta():
        # Launch posture: signing in IS joining. Approved on arrival, with the
        # same welcome credits a manual approval grants.
        beta.ensure_member(db, user)
    _, token, _ = accounts.start_session(db, user_id=user.id,
        user_agent=request.headers.get("user-agent"), ip=client_ip(request))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return _bounce("retry")
    response = RedirectResponse("/", status_code=303)
    set_session_cookie(response, token)
    response.delete_cookie(COOKIE, path="/api/auth/google")
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response
