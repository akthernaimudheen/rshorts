"""voice_previews.py — hear a narrator before spending a credit on one.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Choosing a voice from a one-line description is guessing. The alternative was
generating a whole video to find out, which costs credits and minutes, so in
practice nobody would change voice at all and the catalogue would be
decoration.

WHY THIS IS ALMOST FREE
-----------------------
The sample text is FIXED and identical for every voice and every user. So the
entire catalogue is one synthesis per voice, ever - about four hundred
characters in total across five voices - and every later listen is a file
read. Caching per user, or letting the text vary, would turn a one-off cost
into a per-request one for no benefit: nobody needs a personalised sample of a
stock voice.

That also makes the cache safe to share. It holds no customer content: a fixed
sentence in a public voice is not private to whoever asked for it first, which
is exactly why the paid narration cache is per-user and this one is not.

THE BUDGET IS SEPARATE ON PURPOSE
---------------------------------
Previews must not eat the narration budget that real videos depend on. A
listener clicking through five voices should never be the reason a creator
cannot render, so this has its own small ceiling and its own rate limit, and
it charges no credits.
"""

from __future__ import annotations

import hashlib
import os
import threading

import deepgram_voices

# One sentence, chosen to exercise a voice rather than sell anything: a mix of
# vowel sounds, a comma to hear phrasing and a full stop to hear how it lands.
# Changing it invalidates every cached sample, which is why it is a constant
# and not configurable.
SAMPLE_TEXT = ("Here's how this voice sounds when it's telling you something "
               "worth hearing.")

PREVIEW_VERSION = "1"

_lock = threading.Lock()


def _int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return max(1, min(value, maximum))


def enabled() -> bool:
    return (os.environ.get("VOICE_PREVIEWS_ENABLED", "true").strip().lower()
            in {"1", "true", "yes", "on"})


def max_syntheses() -> int:
    """How many previews may ever be synthesised.

    Sized so the whole catalogue can be built a few times over - after a text
    change, say - and no further. There is no legitimate path that needs
    hundreds: the sample is fixed, so a request either hits the cache or is
    one of a handful of first-time misses.
    """
    return _int("VOICE_PREVIEW_MAX_SYNTHESES", 40, 400)


def cache_dir() -> str:
    root = os.environ.get("VOICE_PREVIEW_DIR", "").strip()
    if root:
        return root
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "assets", "voice_previews")


def _counter_path() -> str:
    return os.path.join(cache_dir(), "syntheses.count")


def _syntheses() -> int:
    try:
        with open(_counter_path(), "r", encoding="utf-8") as handle:
            return int(handle.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def _note_synthesis() -> None:
    # Read BEFORE opening for write. open("w") truncates first, so reading
    # inside the with-block always saw an empty file and the counter was
    # permanently stuck at one - a budget that could never be reached.
    current = _syntheses()
    try:
        os.makedirs(cache_dir(), exist_ok=True)
        with open(_counter_path(), "w", encoding="utf-8") as handle:
            handle.write(str(current + 1))
    except OSError:
        pass


def budget_remaining() -> int:
    return max(0, max_syntheses() - _syntheses())


def sample_path(voice: str) -> str:
    """Where a voice's sample lives. Keyed by model and text version.

    The model is in the key rather than the short name so a catalogue edit
    that repoints a name at a different model cannot serve the old recording
    under the new label.
    """
    model = deepgram_voices.model_for(voice) or "unknown"
    digest = hashlib.sha256(
        f"{model}\x00{SAMPLE_TEXT}\x00{PREVIEW_VERSION}".encode()).hexdigest()[:24]
    return os.path.join(cache_dir(), f"{voice}-{digest}.wav")


def cached(voice: str) -> str | None:
    path = sample_path(voice)
    if os.path.isfile(path) and os.path.getsize(path) > 1000:
        import narration_provider
        narration_provider.finalize_wav_header(path)
        return path
    return None


class PreviewUnavailable(Exception):
    """Static codes only, never a provider response."""


def get_or_create(voice: str, log=None) -> str:
    """The sample file for one voice, synthesising it once if needed."""
    say = log or (lambda message: None)
    key = deepgram_voices.normalise(voice)
    if not key:
        raise PreviewUnavailable("unknown_voice")
    if not enabled():
        raise PreviewUnavailable("previews_disabled")

    existing = cached(key)
    if existing:
        return existing

    with _lock:
        # Re-check inside the lock: several listeners clicking the same new
        # voice at once must produce one synthesis, not one each.
        existing = cached(key)
        if existing:
            return existing
        if budget_remaining() <= 0:
            raise PreviewUnavailable("preview_budget_exhausted")

        import narration_provider
        if not narration_provider.configured():
            raise PreviewUnavailable("provider_not_configured")

        model = deepgram_voices.model_for(key)
        path = sample_path(key)
        os.makedirs(cache_dir(), exist_ok=True)
        temporary = path + ".part"
        try:
            from pathlib import Path
            narration_provider._request(
                SAMPLE_TEXT, model,
                narration_provider.speed("energetic"), Path(temporary))
        except Exception as exc:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            say(f"voice preview failed for {key}: {type(exc).__name__}")
            raise PreviewUnavailable("provider_error") from None
        # Only counted once a real file landed, so a failing provider cannot
        # burn the allowance without producing anything.
        os.replace(temporary, path)
        narration_provider.finalize_wav_header(path)
        _note_synthesis()
        say(f"voice preview synthesised for {key} ({model})")
        return path


def status() -> dict:
    """What an operator needs to see."""
    return {
        "enabled": enabled(),
        "sampleText": SAMPLE_TEXT,
        "synthesised": _syntheses(),
        "maxSyntheses": max_syntheses(),
        "cached": sorted(v for v in deepgram_voices.VOICES if cached(v)),
    }
