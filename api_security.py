"""api_security.py — security headers, rate limiting, safe error shaping.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Three concerns that every route needs and none should re-implement:

* **Headers / CSP.** Applied once as middleware rather than per-route, because
  a header you have to remember to add is a header you will forget.
* **Rate limits.** Redis-backed when configured so limits hold across API
  replicas; an in-process fallback keeps local dev and tests working, and is
  explicitly *not* sufficient for production behind more than one process.
* **Error shaping.** Handlers raise `SafeError`, which carries a message we are
  willing to show a stranger. Anything else becomes a generic 500 with a
  correlation id, so stack traces, filesystem paths and provider keys cannot
  leave the server.
"""

import logging
import os
import time
import uuid
from collections import defaultdict, deque

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

log = logging.getLogger("api.security")

IS_PRODUCTION = os.environ.get("APP_ENV", "development").lower() == "production"


# --------------------------------------------------------------------------- #
# safe errors
# --------------------------------------------------------------------------- #

class SafeError(HTTPException):
    """An error whose message is safe to show a caller.

    Everything else is assumed unsafe. That default is the point: a new code
    path leaks nothing until someone deliberately marks a message shareable."""

    def __init__(self, status_code: int, message: str, code: str | None = None):
        super().__init__(status_code=status_code, detail=message)
        self.code = code or "error"


def install_error_handlers(app):
    @app.exception_handler(SafeError)
    async def _safe(request: Request, exc: SafeError):
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.detail}},
            status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        # Correlation id ties the customer's "it broke" to a log line without
        # putting anything sensitive in the response body.
        correlation = getattr(request.state, "request_id", None) or uuid.uuid4().hex
        log.exception("unhandled error", extra={"request_id": correlation,
                                                "path": request.url.path})
        return JSONResponse(
            {"error": {"code": "internal_error",
                       "message": "Something went wrong.",
                       "requestId": correlation}},
            status_code=500)


# --------------------------------------------------------------------------- #
# rate limiting
# --------------------------------------------------------------------------- #

# (limit, window seconds). Login and registration are deliberately tight: they
# are the endpoints worth brute-forcing.
RATE_LIMITS = {
    "register": (int(os.environ.get("RL_REGISTER", "5")), 3600),
    "login": (int(os.environ.get("RL_LOGIN", "10")), 900),
    "password_reset": (int(os.environ.get("RL_RESET", "5")), 3600),
    "upload": (int(os.environ.get("RL_UPLOAD", "20")), 3600),
    "job_create": (int(os.environ.get("RL_JOB", "30")), 3600),
    # Cheap after the first hit - the sample is fixed and cached - but the
    # first request for a voice is a paid synthesis, so one account must not
    # be able to walk the catalogue in a loop.
    "voice_preview": (int(os.environ.get("RL_VOICE_PREVIEW", "60")), 3600),
    "download": (int(os.environ.get("RL_DOWNLOAD", "120")), 3600),
    # Drafting a story costs no credits, which is exactly why it needs a limit
    # of its own: it is the one creative action with nothing in front of it.
    # Every call spends text tokens from a shared daily pool, so an unbounded
    # regenerate button is a way for one account to empty the day. The per-user
    # ceiling in `text_budget` is the real backstop; this stops a stuck client
    # reaching it in a minute.
    "story_draft": (int(os.environ.get("RL_STORY_DRAFT", "40")), 3600),
    # Scene manifest & inspection (Phase 6.1 Read-Only)
    "clip_scenes": (int(os.environ.get("RL_CLIP_SCENES", "120")), 3600),
    # Scene replacement SEARCH only. Each call can dispatch up to
    # SCENE_REPLACE_MAX_VISION_CALLS paid verifications, so it cannot share the
    # read bucket: at 120/hour that was a path to ~600 vision calls an hour
    # from one account. 20/hour caps it near 100, still far above what a
    # creator fixing scenes by hand will ever do.
    "scene_propose": (int(os.environ.get("RL_SCENE_PROPOSE", "20")), 3600),
}

_local_hits: dict[str, deque] = defaultdict(deque)
_redis = None


def set_redis(client) -> None:
    global _redis
    _redis = client


def _redis_allow(bucket: str, limit: int, window: int) -> bool | None:
    """None means "Redis unavailable, fall back" — an outage must not lock
    every customer out of their account."""
    if _redis is None:
        return None
    try:
        key = f"rl:{bucket}"
        count = _redis.incr(key)
        if count == 1:
            _redis.expire(key, window)
        return int(count) <= limit
    except Exception:
        log.warning("rate-limit backend unavailable; using in-process counter")
        return None


def _local_allow(bucket: str, limit: int, window: int) -> bool:
    now = time.time()
    hits = _local_hits[bucket]
    while hits and hits[0] <= now - window:
        hits.popleft()
    if len(hits) >= limit:
        return False
    hits.append(now)
    return True


def check_rate_limit(name: str, identifier: str) -> None:
    """Raises 429 when over budget. `identifier` should be the most specific
    stable thing available — user id when signed in, client IP otherwise."""
    limit, window = RATE_LIMITS.get(name, (60, 3600))
    bucket = f"{name}:{identifier}"
    allowed = _redis_allow(bucket, limit, window)
    if allowed is None:
        allowed = _local_allow(bucket, limit, window)
    if not allowed:
        raise SafeError(429, "Too many requests. Try again later.",
                        code="rate_limited")


def reset_rate_limits_for_tests() -> None:
    _local_hits.clear()


def client_ip(request: Request) -> str:
    """Trust X-Forwarded-For only when a proxy is declared, otherwise a caller
    can spoof the header and dodge every per-IP limit."""
    if os.environ.get("TRUST_PROXY_HEADERS", "").lower() in ("1", "true", "yes"):
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# --------------------------------------------------------------------------- #
# headers
# --------------------------------------------------------------------------- #

# The dashboard is a Vite bundle. 'unsafe-inline' for styles is required by the
# current build; script-src stays strict. media-src blob: is needed because
# clip preview/download stream into a Blob URL rather than a public file URL.
_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "img-src 'self' data: blob: https://*.googleusercontent.com https://images.pexels.com https://cdn.pixabay.com; "
    "media-src 'self' blob: https://*.pexels.com https://*.pixabay.com; "
    "font-src 'self' data: https://fonts.gstatic.com; "
    "connect-src 'self' https://accounts.google.com; "
    "frame-src 'self' https://www.youtube.com https://www.youtube-nocookie.com; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self' https://accounts.google.com"
)


class SecurityHeadersMiddleware:
    """Applied to every response, including errors."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                extra = {
                    b"x-content-type-options": b"nosniff",
                    b"x-frame-options": b"DENY",
                    b"referrer-policy": b"strict-origin-when-cross-origin",
                    b"cross-origin-opener-policy": b"same-origin",
                    b"cross-origin-resource-policy": b"cross-origin",
                    b"permissions-policy": b"camera=(), microphone=(), geolocation=()",
                    b"content-security-policy": _CSP.encode(),
                    b"x-request-id": request_id.encode(),
                }
                if IS_PRODUCTION:
                    # Only over real TLS; sending it in dev poisons localhost.
                    extra[b"strict-transport-security"] = \
                        b"max-age=31536000; includeSubDomains"
                present = {k.lower() for k, _ in headers}
                for key, value in extra.items():
                    if key not in present:
                        headers.append((key, value))
            await send(message)

        scope.setdefault("state", {})["request_id"] = request_id
        await self.app(scope, receive, send_with_headers)


# --------------------------------------------------------------------------- #
# cookies
# --------------------------------------------------------------------------- #

def session_cookie_kwargs() -> dict:
    """Secure attributes come from the environment, not a guess.

    `secure` must be off for plain-HTTP local development or the browser drops
    the cookie and nothing works; it must be on in production or the session
    travels in clear text."""
    samesite = os.environ.get("COOKIE_SAMESITE", "lax").lower()
    secure = IS_PRODUCTION or os.environ.get(
        "COOKIE_SECURE", "").lower() in ("1", "true", "yes")
    if samesite == "none":
        secure = True
    kwargs = {
        "httponly": True,           # never readable from JavaScript
        "secure": secure,
        "samesite": samesite,
        "path": "/",
    }
    domain = os.environ.get("COOKIE_DOMAIN", "").strip()
    if domain:
        kwargs["domain"] = domain
    return kwargs
