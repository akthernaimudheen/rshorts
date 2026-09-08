"""deepgram_voices.py — the narrator catalogue the creator actually picks from.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Until now the interface offered Piper's bundled voices - Amy and one male
alternative - while paid narration used a single server-wide Deepgram model
nobody could see or change. So the selector was describing a voice the public
beta never used, and the voice it did use was invisible.

WHY A SERVER-SIDE ALLOW-LIST
----------------------------
A voice arrives as a job parameter, which means it arrives from a request. The
model id is interpolated into a provider URL and billed per character, so it
is never taken on trust: a request names a SHORT KEY from this table, and the
provider model id is looked up here. An unknown key is refused rather than
passed through.

Every id below was confirmed against the configured Deepgram endpoint on
8 Sep 2026 with local/_verify_voices.py, which is also how a new one should be
added - the catalogue is not a place to guess names.
"""

from __future__ import annotations

import os

# short key -> what the creator sees and what the provider is asked for.
VOICES = {
    "aries": {
        "model": "aura-2-aries-en",
        "label": "Aries",
        "description": "Warm, energetic, caring. Male.",
        "gender": "masculine",
        "accent": "American",
    },
    "thalia": {
        "model": "aura-2-thalia-en",
        "label": "Thalia",
        "description": "Clear, confident, enthusiastic. Female.",
        "gender": "feminine",
        "accent": "American",
    },
    "andromeda": {
        "model": "aura-2-andromeda-en",
        "label": "Andromeda",
        "description": "Casual and expressive. Female.",
        "gender": "feminine",
        "accent": "American",
    },
    "helena": {
        "model": "aura-2-helena-en",
        "label": "Helena",
        "description": "Natural and friendly, slightly raspy. Female.",
        "gender": "feminine",
        "accent": "American",
    },
    "apollo": {
        "model": "aura-2-apollo-en",
        "label": "Apollo",
        "description": "Confident and casual. Male.",
        "gender": "masculine",
        "accent": "American",
    },
}

DEFAULT_VOICE = "aries"


def default_voice() -> str:
    """The configured default, falling back to Aries if it is nonsense.

    An operator can move the default with DEEPGRAM_DEFAULT_VOICE, but only to
    a voice in this table - a typo must not leave new jobs with no narrator.
    """
    configured = (os.environ.get("DEEPGRAM_DEFAULT_VOICE", "") or "").strip().lower()
    return configured if configured in VOICES else DEFAULT_VOICE


def is_valid(key: str | None) -> bool:
    return bool(key) and str(key).strip().lower() in VOICES


def model_for(key: str | None) -> str | None:
    """The provider model id for a short key, or None if unknown.

    Returning None rather than a default is deliberate: a caller that cannot
    resolve the voice a job asked for must fail visibly, not quietly narrate
    in a different one.
    """
    entry = VOICES.get(str(key or "").strip().lower())
    return entry["model"] if entry else None


def label_for(key: str | None) -> str:
    entry = VOICES.get(str(key or "").strip().lower())
    return entry["label"] if entry else str(key or "unknown")


def normalise(key: str | None) -> str | None:
    """Canonical short key, or None. Never falls back."""
    lowered = str(key or "").strip().lower()
    return lowered if lowered in VOICES else None


def catalogue() -> list:
    """What the interface offers, default first."""
    default = default_voice()
    ordered = [default] + [k for k in VOICES if k != default]
    return [{
        "id": key,
        "label": VOICES[key]["label"],
        "description": VOICES[key]["description"],
        "gender": VOICES[key]["gender"],
        "accent": VOICES[key]["accent"],
        "default": key == default,
    } for key in ordered]
