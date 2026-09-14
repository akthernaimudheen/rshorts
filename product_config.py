"""product_config.py — single source of truth for product identity and beta scope.

FIRST-PARTY MODULE. Written for the commercial beta; not derived from upstream
OpenShorts code or from the deleted commercially-licensed cloud package.

Two jobs:

1. **Branding.** Every customer-facing string (UI, page titles, emails, legal
   pages, API metadata) resolves through here, so the placeholder identity can
   be replaced in one place once the operating entity is decided.

2. **Beta surface.** The first beta accepts authorised uploads and YouTube
   video links for clipping.
   ``BETA_ALLOWED_ROUTES`` is the allow-list the API enforces; anything outside
   it is served 404, so half-finished or out-of-scope features cannot be
   reached even by direct request. Disabling here is reversible and auditable,
   which is why it is preferred over deleting the upstream code paths.

PLACEHOLDERS
------------
The values below are NOT a real business identity. They must be replaced
before any customer sees them — see OPERATOR_PLACEHOLDERS at the bottom, which
the readiness check reads to refuse an unconfigured production start.
"""

import os

# --------------------------------------------------------------------------- #
# Brand
# --------------------------------------------------------------------------- #

# Product name selected by the owner. The legal identity remains unconfigured.
PRODUCT_NAME = os.environ.get("PRODUCT_NAME", "PromptToShort")
LEGAL_OPERATOR_NAME = os.environ.get("LEGAL_OPERATOR_NAME", "[LEGAL_OPERATOR_NAME]")
PRODUCT_DOMAIN = os.environ.get("PRODUCT_DOMAIN", "[PRODUCT_DOMAIN]")
SUPPORT_EMAIL = os.environ.get("SUPPORT_EMAIL", "[SUPPORT_EMAIL]")

# Short customer-facing description. No claims about compliance, security
# posture, retention guarantees or model training — those need legal sign-off.
PRODUCT_TAGLINE = os.environ.get(
    "PRODUCT_TAGLINE",
    "Upload a video you own and get vertical clips with captions.")

BRAND = {
    "productName": PRODUCT_NAME,
    "operator": LEGAL_OPERATOR_NAME,
    "domain": PRODUCT_DOMAIN,
    "supportEmail": SUPPORT_EMAIL,
    "tagline": PRODUCT_TAGLINE,
}


# --------------------------------------------------------------------------- #
# Beta scope
# --------------------------------------------------------------------------- #

# Turning this off restores the full upstream route surface. It exists so the
# gate can be exercised in tests, NOT as a production toggle: the disabled
# features have not been reviewed for tenant isolation, durability or
# third-party licensing.
BETA_SCOPE_ENFORCED = os.environ.get(
    "BETA_SCOPE_ENFORCED", "true").lower() not in ("0", "false", "no")

# Exact paths reachable in the beta. Anything not matched here (after the
# templated-segment normalisation in beta_gate) is 404'd.
#
# The beta loop is: sign in -> provide a file or authorised YouTube video ->
# transcribe -> pick moments -> vertical captioned clips -> private download.
BETA_ALLOWED_ROUTES = frozenset({
    "GET /privacy",
    "GET /terms",
    "GET /app",
    "GET /pricing",
    "GET /faceless-video-generator",
    "GET /video-to-shorts",
    "GET /script-to-video",
    "GET /api/health",
    "POST /api/ranking/jobs/{job_id}/review",
    "GET /api/auth/google/start",
    "GET /api/auth/google/callback",
    "GET /api/beta/application",
    "POST /api/beta/application",
    "GET /api/admin/beta/overview",
    "GET /api/admin/beta/applications",
    "POST /api/admin/beta/applications/{user_id}",
    "POST /api/admin/beta/controls",
    "GET /api/admin/beta/jobs",
    "GET /api/admin/beta/credits",
    "GET /api/admin/clips/held",
    "GET /api/admin/clips/{clip_id}/review",
    "POST /api/admin/clips/{clip_id}/release",
    "POST /api/admin/clips/{clip_id}/reject",
    "POST /api/admin/clips/{clip_id}/rerender",
    "POST /api/admin/clips/{clip_id}/scenes/{beat}/{shot}/accept",
    "POST /api/admin/clips/{clip_id}/scenes/{beat}/{shot}/replace",
    "GET /api/admin/beta/audit",
    # liveness / readiness / build info
    "GET /health",
    "GET /health/live",
    "GET /health/ready",
    "GET /api/config",

    # account + session (first-party auth module)
    "POST /api/auth/register",
    "POST /api/auth/login",
    "POST /api/auth/logout",
    "GET  /api/auth/me",
    "POST /api/auth/verify-email",
    "POST /api/auth/request-password-reset",
    "POST /api/auth/reset-password",
    "GET  /api/auth/csrf",

    # invitations (admin issues, anonymous redeems during register)
    "POST /api/admin/invitations",
    "GET  /api/admin/invitations",
    "DELETE /api/admin/invitations/{invitation_id}",

    # admin credit grants + operator controls
    "POST /api/admin/credits/grant",
    "POST /api/admin/credits/reset",
    "POST /api/admin/credits/reset-self",
    "GET  /api/admin/users",
    "POST /api/admin/kill-switch",
    "GET  /api/admin/kill-switch",

    # entitlements shown in the UI (no checkout in the beta)
    "GET /api/entitlements",
    "GET /api/usage",

    # upload -> process -> status -> private download
    "POST /api/uploads",
    "POST /api/sources/youtube",
    # No PUT /api/uploads/{id}: the beta uploads in a single POST. The legacy
    # two-step presign/PUT flow was unregistered in Phase 3, so leaving it
    # allow-listed would have declared a route nothing implements.
    "DELETE /api/uploads/{upload_id}",
    "POST /api/process",
    "GET /api/status/{job_id}",
    "POST /api/jobs/{job_id}/cancel",
    "GET /api/jobs",
    "POST /api/faceless/generate",
    # The story step: write a draft, read it back, edit it. None of the three
    # reserves a credit or calls a media provider.
    "POST /api/faceless/story",
    "GET /api/faceless/story/{draft_id}",
    "PATCH /api/faceless/story/{draft_id}",
    "POST /api/ranking/generate",
    "GET /api/ranking/capability",
    "GET /api/faceless/capability",
    "GET /api/voices/{voice_id}/preview",
    "GET /api/clips",
    "GET /api/clips/{clip_id}/download",
    "GET /api/clips/{clip_id}/export/fcpxml",
    "GET /api/clips/{clip_id}/export/premiere",
    "GET /api/clips/{clip_id}/export/edl",
    # A creator taking their own held export. Owner-scoped and audited; it is
    # not the operator route with the check removed.
    "POST /api/clips/{clip_id}/release",
    # Public and unauthenticated by design: a sitemap a crawler cannot fetch
    # is not a sitemap.
    "GET /sitemap.xml",
    "GET /api/clips/{clip_id}/preview",
    # Owner-scoped scene manifest and inspection (Phase 6.1 Read-Only)
    "GET /api/clips/{clip_id}/scenes",
    "GET /api/clips/{clip_id}/scenes/{beat}/{shot}/preview",
    # Creator scene replacement (Phase 6.3). These were implemented but never
    # listed here, so the gate 404'd all three in production and in every test
    # that reached them over HTTP - the feature existed and could not be used.
    # Each route still refuses on its own when SCENE_LEVEL_EDITING_ENABLED is
    # off; listing a route makes it reachable, not enabled.
    "POST /api/clips/{clip_id}/scenes/{beat}/{shot}/replace/propose",
    "GET /api/clips/{clip_id}/scenes/{beat}/{shot}/candidate/{candidate_id}/preview",
    "POST /api/clips/{clip_id}/scenes/{beat}/{shot}/replace",
    "DELETE /api/jobs/{job_id}",
})

# --------------------------------------------------------------------------- #
# launch posture: one tool, faceless, until the others earn their place back
# --------------------------------------------------------------------------- #

_LAUNCH_FACELESS_ONLY = os.environ.get(
    "LAUNCH_FACELESS_ONLY", "false").lower() in ("1", "true", "yes", "on")

# SUBMISSION routes of the two tools outside the launch focus — vertical clips
# from your own video, and the ranking countdown. Held exports, clip preview,
# download and admin review stay reachable: a faceless render can still be
# held, reviewed and released. Reversal is one .env line.
_FACELESS_ONLY_LOCKED = frozenset({
    "POST /api/uploads",
    "POST /api/sources/youtube",
    "DELETE /api/uploads/{upload_id}",
    "POST /api/process",
    "POST /api/ranking/generate",
    "GET /api/ranking/capability",
})

if _LAUNCH_FACELESS_ONLY:
    BETA_ALLOWED_ROUTES = frozenset(
        route for route in BETA_ALLOWED_ROUTES
        if route not in _FACELESS_ONLY_LOCKED)


def launch_flags() -> dict:
    """What /api/auth/me tells the dashboard about the launch posture, so the
    UI and the server can never disagree about which tools exist or what the
    free tier and the launch price are."""
    import scene_review
    return {
        "facelessOnly": _LAUNCH_FACELESS_ONLY,
        "openBeta": os.environ.get(
            "LAUNCH_OPEN_BETA", "false").lower() in ("1", "true", "yes", "on"),
        "dailyCredits": int(os.environ.get("LAUNCH_DAILY_CREDITS", "0") or 0),
        "priceMonthly": int(os.environ.get("LAUNCH_PRICE_MONTHLY", "9")),
        "sceneLevelEditing": scene_review.is_scene_editing_enabled(),
    }


# Documented reasons, surfaced in the handoff and in docs/BETA_SCOPE.md.
# Features whose CODE is ready but whose DEPENDENCIES are not cleared for
# commercial use. Kept separate from BETA_DISABLED_FEATURES (scope decisions)
# and from provider configuration (operational), because these three unblock
# in completely different ways: scope is a product call, providers are a
# config change, and these need a lawyer or a different dependency.
#
# A feature listed here MUST refuse at the API boundary even when its code
# path works and its providers are configured. Working code is not permission.
LICENCE_BLOCKED_FEATURES = {
    "ai_spokesperson": {
        "blocker": "Three independent blockers, any one of which is "
                   "sufficient. (1) Product scope: generating a synthetic "
                   "human spokesperson is explicitly out of beta scope. "
                   "(2) Cost: it depends on fal.ai for actor images and "
                   "b-roll and on ElevenLabs for voice, both billed "
                   "per-video. In a beta with admin-granted credits and no "
                   "payments, every job is an unpriced cost to the operator. "
                   "(3) Likeness: it produces a synthetic person and "
                   "lip-syncs speech to them, which needs a disclosure and "
                   "likeness-rights position and a read of each provider's "
                   "content terms.",
        "unblock": "A product decision to include synthetic presenters, a "
                   "billing path that recovers per-video provider cost, and "
                   "a written likeness/disclosure position reviewed against "
                   "fal.ai and ElevenLabs content terms.",
        "owner": "product + legal + billing",
    },
    "faceless_video": {
        "blocker": "Amy's commercial status is unverified. Review the exact "
                   "Piper engine version (including GPL obligations where applicable), "
                   "voice model, referenced dataset terms and intended output use. "
                   "A separate executable does not itself settle licensing.",
        "unblock": "Record a review of the engine, Amy model card and referenced "
                   "terms for the intended deployment, or select a cleared replacement. "
                   "Private-test availability is not commercial clearance.",
        "owner": "legal",
    },
}


def licence_blocked(feature: str) -> dict | None:
    """The blocker for a feature, or None when it is clear to ship."""
    return LICENCE_BLOCKED_FEATURES.get(feature)


BETA_DISABLED_FEATURES = {
    "arbitrary_url_ingestion": "Only canonical YouTube video pages are accepted; "
                               "other remote URLs stay blocked to prevent SSRF.",
    "social_publishing": "Out of beta scope; needs per-platform ToS review.",
    "ai_spokesperson": "Out of beta scope (upstream saasshorts); needs "
                       "third-party model licensing review.",
    "public_gallery": "Beta has no public file URLs or public pages.",
    "faceless_video": "Available only through the protected worker when its "
                      "voice and provider gates pass. Amy remains commercially "
                      "unverified and is restricted to explicitly enabled private tests.",
    "thumbnail_studio": "Out of beta scope; depends on image-generation terms.",
    "clip_editing_suite": "Re-render / reframe / hooks / effects / translate are "
                          "deferred until they run through the durable job "
                          "store with ownership checks.",
    "remotion_render": "Remotion's commercial eligibility is not documented for "
                       "this build; removed from the production path.",
    "billing_checkout": "No payments in the beta. Entitlements are admin-granted.",
}


# --------------------------------------------------------------------------- #
# Operator placeholders — production must not start with these unresolved
# --------------------------------------------------------------------------- #

OPERATOR_PLACEHOLDERS = {
    "PRODUCT_NAME": PRODUCT_NAME,
    "LEGAL_OPERATOR_NAME": LEGAL_OPERATOR_NAME,
    "PRODUCT_DOMAIN": PRODUCT_DOMAIN,
    "SUPPORT_EMAIL": SUPPORT_EMAIL,
}


def unresolved_placeholders():
    """Names still holding a bracketed placeholder value."""
    return sorted(k for k, v in OPERATOR_PLACEHOLDERS.items()
                  if not v or (v.startswith("[") and v.endswith("]")))


def public_brand():
    """Brand dict safe to serialise to the browser."""
    return dict(BRAND)
