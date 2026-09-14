"""beta_gate.py — hard allow-list for the beta's HTTP surface.

FIRST-PARTY MODULE. Not derived from upstream OpenShorts code or from the
deleted commercially-licensed cloud package.

The upstream app exposes ~57 routes covering social publishing, public
galleries, AI-spokesperson generation, a thumbnail studio and an editing suite.
The beta sells one loop: upload a file you own, get captioned vertical clips
back, download them privately.

Rather than delete working upstream code (a large, risky diff that also throws
away work), unscoped routes are refused at the ASGI layer. That gives a
property worth having: the allow-list in product_config is the *complete*
description of what is reachable, and a route added by accident is closed by
default rather than open by default.

Refusals return 404, not 403 — a disabled feature should be indistinguishable
from one that was never built.
"""

import re

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

import product_config

# Static asset prefixes the SPA needs. These are not API surface.
_FRONTEND_ROUTES = frozenset({
    "/",
    "/app",
    "/pricing",
    "/faceless-video-generator",
    "/video-to-shorts",
    "/script-to-video",
    "/privacy",
    "/terms",
})

_STATIC_PREFIXES = ("/assets/", "/static/", "/favicon", "/manifest",
                    "/robots.txt", "/apple-touch-icon")

# Path segments that are opaque identifiers get normalised back to their
# templated form so the allow-list stays readable.
_UUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_OPAQUE = re.compile(r"^[A-Za-z0-9_-]{16,}$")   # storage ids, tokens
_NUMERIC = re.compile(r"^\d+$")


def _normalise(path: str) -> str:
    """Collapse identifier segments so /api/status/<uuid> matches the template.

    Applied to BOTH the allow-list and the incoming path, so a declared
    ``{job_id}`` and a real uuid land on the same string.
    """
    parts = path.rstrip("/").split("/")
    out = []
    for i, part in enumerate(parts):
        templated = part.startswith("{") and part.endswith("}")
        prev = parts[i - 1] if i > 0 else ""
        is_voice_param = (prev == "voices" and i + 1 < len(parts) and parts[i + 1] == "preview")
        if templated or _UUID.match(part) or _NUMERIC.match(part) or _OPAQUE.match(part) or is_voice_param:
            out.append("{id}")
        else:
            out.append(part)
    return "/".join(out) or "/"


def _allowed_set():
    """Allow-list normalised the same way as incoming requests."""
    allowed = set()
    for entry in product_config.BETA_ALLOWED_ROUTES:
        method, _, path = entry.partition(" ")
        allowed.add((method.strip().upper(), _normalise(path.strip())))
    return allowed


class BetaScopeMiddleware:
    """Refuse any request outside the documented beta surface."""

    def __init__(self, app: ASGIApp):
        self.app = app
        self._allowed = _allowed_set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        from approval_beta import enabled
        if scope["type"] != "http" or (not product_config.BETA_SCOPE_ENFORCED and not enabled()):
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "/")
        method = scope.get("method", "GET").upper()

        # Allow CORS preflight requests to reach CORSMiddleware
        if method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        # The SPA itself and its bundled assets are always served; the gate is
        # about API surface, and the frontend only calls allowed endpoints.
        clean_path = path.rstrip("/") or "/"
        if clean_path in _FRONTEND_ROUTES or path.startswith(_STATIC_PREFIXES) or (not path.startswith("/api/") and "." in path.rsplit("/", 1)[-1]):
            await self.app(scope, receive, send)
            return

        if (method, _normalise(path)) in self._allowed:
            await self.app(scope, receive, send)
            return

        # HEAD mirrors GET.
        if method == "HEAD" and ("GET", _normalise(path)) in self._allowed:
            await self.app(scope, receive, send)
            return

        response = JSONResponse({"detail": "Not Found"}, status_code=404)
        await response(scope, receive, send)


def disabled_feature_report():
    """What the gate closes and why — for docs and the admin surface."""
    return dict(product_config.BETA_DISABLED_FEATURES)
