"""provider_config.py — where provider credentials come from, and what may be
said about them.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Credentials are read from the process environment at call time and never
returned, logged or rendered. This module exists so there is exactly one place
that knows how to answer "is X configured?" without anyone being tempted to
answer it by passing the value around.

Three rules:

* **Presence, never value.** Every function here returns a bool or a redacted
  fingerprint. Nothing returns a key. A caller that needs the key reads
  `os.environ` directly at the point of use, so the value has the shortest
  possible life.
* **Read at call time.** Not captured at import. Rotating a key is then a
  process restart, not a rebuild, and tests can clear it.
* **Absence means off.** A missing provider disables the feature that needs it
  rather than falling back to a default provider. Transcript text leaving the
  machine is a disclosure obligation, so it must never start happening because
  a variable was unset.
"""

import hashlib
import os

# name -> the env var that enables it
PROVIDERS = {
    "llm": "LLM_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "pexels": "PEXELS_API_KEY",
    "pixabay": "PIXABAY_API_KEY",
}

# Features that cannot run without at least one of the listed providers.
FEATURE_REQUIREMENTS = {
    "moment_selection": ("llm", "gemini"),
    "vision_fallback": ("gemini",),
    "stock_footage": ("pexels", "pixabay"),
}


def _value(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def configured(provider: str) -> bool:
    """Is this provider usable?

    A blank value counts as unconfigured: an empty variable is how a .env
    disables a provider, and reading it as 'configured' would send traffic
    nowhere with a confusing error."""
    var = PROVIDERS.get(provider)
    return bool(var and _value(var))


def any_configured(*providers: str) -> bool:
    return any(configured(p) for p in providers)


def feature_available(feature: str) -> bool:
    if feature == "stock_footage":
        # Pexels/Pixabay need credentials; Openverse/Wikimedia do not, but
        # remain explicit operator opt-ins because their per-asset licences
        # and attribution duties differ.
        pexels = configured("pexels") and _flag("STOCK_PEXELS_ENABLED", True)
        pixabay = configured("pixabay") and _flag("STOCK_PIXABAY_ENABLED", True)
        openverse = _flag("STOCK_OPENVERSE_ENABLED", False)
        wikimedia = _flag("STOCK_WIKIMEDIA_ENABLED", False)
        return pexels or pixabay or openverse or wikimedia
    required = FEATURE_REQUIREMENTS.get(feature)
    if not required:
        return True
    return any_configured(*required)


def _flag(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def fingerprint(provider: str) -> str | None:
    """A short, non-reversible tag for a configured key.

    Lets an operator confirm *which* key is loaded across two environments
    without either of them ever printing the key. Truncated SHA-256, which is
    not reversible and not enough material to brute-force a 40+ char key."""
    var = PROVIDERS.get(provider)
    if not var:
        return None
    value = _value(var)
    if not value:
        return None
    return hashlib.sha256(value.encode()).hexdigest()[:8]


def status() -> dict:
    """Operator-facing summary. Presence and fingerprint only — never a value.

    Safe to log and safe to return from an admin endpoint. Deliberately not
    part of the public /api/config: which providers an operator has wired up
    is not a customer's business."""
    return {
        "providers": {
            name: {"configured": configured(name),
                   "fingerprint": fingerprint(name)}
            for name in PROVIDERS
        },
        "features": {
            feature: feature_available(feature)
            for feature in FEATURE_REQUIREMENTS
        },
    }


def warn_on_insecure_env_file(path: str = ".env", log=None) -> str | None:
    """Warn when the .env is group- or world-readable.

    Not a hard failure: local development legitimately runs with a relaxed
    umask, and refusing to start would be worse than saying so. In production
    the keys should come from the orchestrator's secret mechanism and this file
    should not exist at all."""
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        return None
    if mode & 0o077:
        message = (f"{path} is mode {mode:o}; it holds provider credentials. "
                   f"Run: chmod 600 {path}  (or supply the keys through the "
                   f"environment and delete the file).")
        if log is not None:
            log.warning(message)
        return message
    return None
