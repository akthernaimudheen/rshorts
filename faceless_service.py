"""faceless_service.py — topic to narrated short, inside the beta architecture.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

The legacy `faceless_local.py` produced good video but had none of the
properties the commercial beta requires: it wrote to a public directory, took
no account of who asked, charged nobody, and left its output on disk forever.
This module keeps the pipeline and puts it behind the same guarantees the clip
generator already has — authentication, owner-scoped private storage, durable
jobs, credit settlement and retention.

WHAT IS DELIBERATELY DIFFERENT FROM THE LEGACY MODULE
-----------------------------------------------------
* **Nothing is written where a URL can reach it.** Output goes through
  `storage`, under a key derived from the job, and is served only by the
  authenticated owner-scoped clip endpoints.
* **Credits are charged by output length, priced before work starts**, so a
  user cannot request a ten-minute narration on one credit.
* **Every asset gets `expires_at`**, so retention actually removes it.
* **Stock footage is optional.** Without Pexels/Pixabay keys the pipeline uses
  generated gradient cards rather than failing — but it says so, because a
  customer who expected footage should not silently receive cards.
* **The topic is treated as untrusted input.** It reaches an LLM prompt and a
  filename, so it is length-capped and stripped of control characters.
"""

import logging
import os
import re
import shutil

import entitlements
import product_config
import provider_config
import storage
from db import JobKind

log = logging.getLogger("faceless")

MAX_TOPIC_CHARS = 300
MIN_BEATS, MAX_BEATS = 3, 8

# Roughly the credit cost of a clip job of similar output length, so the two
# tools price consistently. A faceless short is cheaper to make than a clip
# job (no download, no source transcription) but not free: it still runs TTS,
# stock fetches and an encode.
CREDITS_PER_BEAT = 1


class FacelessError(Exception):
    """A problem with the request that the user can act on."""


# --------------------------------------------------------------------------- #
# input handling
# --------------------------------------------------------------------------- #

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean_topic(raw: str) -> str:
    """Normalise a topic before it reaches a prompt or a filename.

    Untrusted in two directions: it is interpolated into an LLM prompt, and it
    becomes part of a display name. Control characters are stripped and length
    is capped rather than truncated silently at the far end."""
    if not isinstance(raw, str):
        raise FacelessError("Enter a topic.")
    topic = _CONTROL.sub(" ", raw).strip()
    topic = re.sub(r"\s+", " ", topic)
    if not topic:
        raise FacelessError("Enter a topic.")
    if len(topic) > MAX_TOPIC_CHARS:
        raise FacelessError(
            f"Keep the topic under {MAX_TOPIC_CHARS} characters.")
    return topic


def clamp_beats(value) -> int:
    try:
        beats = int(value)
    except (TypeError, ValueError):
        beats = 5
    return max(MIN_BEATS, min(beats, MAX_BEATS))


def credits_for(beats: int) -> int:
    """Priced before work starts, from the only thing known up front."""
    return max(1, clamp_beats(beats) * CREDITS_PER_BEAT)


def licence_blocker() -> dict | None:
    """Why this tool cannot be sold yet, if it cannot.

    Checked separately from provider configuration because the two unblock
    differently: a missing key is a config change, this needs a different
    dependency or a licence."""
    return product_config.licence_blocked("faceless_video")


def describe_capability() -> dict:
    """What this tool can actually do right now.

    Surfaced to the client so the UI can be honest before the user spends a
    credit, rather than explaining afterwards."""
    blocker = licence_blocker()
    if blocker:
        return {
            "available": False,
            "reason": "licence",
            "detail": blocker["blocker"],
            "voices": [], "stockFootage": False,
            "creditsPerBeat": CREDITS_PER_BEAT,
            "minBeats": MIN_BEATS, "maxBeats": MAX_BEATS,
        }
    return {
        "available": provider_config.feature_available("moment_selection"),
        "reason": None,
        "stockFootage": provider_config.feature_available("stock_footage"),
        "voices": available_voices(),
        "creditsPerBeat": CREDITS_PER_BEAT,
        "minBeats": MIN_BEATS,
        "maxBeats": MAX_BEATS,
    }


def available_voices() -> list:
    """Only voices whose model files are actually present.

    Offering a voice whose .onnx was never downloaded produces a job that
    fails after the credits are reserved."""
    try:
        import faceless_local
    except Exception:
        return []
    out = []
    for name, filename in getattr(faceless_local, "VOICES", {}).items():
        path = os.path.join(faceless_local.VOICES_DIR, filename)
        if os.path.isfile(path):
            out.append(name)
    return out


def validate_request(*, topic: str, beats, voice: str) -> dict:
    """Everything that can be rejected before a credit is reserved.

    The licence check is first and unconditional. A dependency that is not
    cleared for commercial use must refuse even when the code works and the
    providers are configured - otherwise "temporarily disabled" quietly
    becomes "shipped" the day someone sets an API key.
    """
    blocker = licence_blocker()
    if blocker:
        raise FacelessError(
            "Faceless Video is not available in this beta. "
            "It is pending a dependency licence review.")

    if not provider_config.feature_available("moment_selection"):
        raise FacelessError(
            "Script generation is unavailable right now. Please try later.")

    voices = available_voices()
    if not voices:
        raise FacelessError(
            "No narration voice is installed. Please try later.")
    if voice not in voices:
        raise FacelessError(f"Choose one of: {', '.join(voices)}.")

    return {"topic": clean_topic(topic), "beats": clamp_beats(beats),
            "voice": voice}


# --------------------------------------------------------------------------- #
# execution — called by the worker, never by the API
# --------------------------------------------------------------------------- #

def run(db, job, workdir: str, *, on_stage=None, check_cancelled=None) -> list:
    """Produce the short. Returns [{path, name, duration}] for the worker to
    validate and promote.

    Runs in the worker process only. The API never calls this: a faceless
    render is minutes of TTS and encoding and has no business on a request
    thread.
    """
    stage = on_stage or (lambda s: None)
    params = job.params if isinstance(job.params, dict) else {}
    topic = params.get("topic") or ""
    beats = clamp_beats(params.get("beats"))
    voice = params.get("voice") or "amy"

    import faceless_local

    stage("validating")
    if not topic:
        raise FacelessError("This job has no topic.")

    stage("selecting")            # script generation
    script = faceless_local.write_script(topic, beats, log=_relay(stage))
    if check_cancelled:
        check_cancelled()

    stage("transcribing")         # narration synthesis
    vo_wav, durations = faceless_local.synth_voice(
        script.beats, voice, workdir, log=_relay(stage))
    if check_cancelled:
        check_cancelled()

    stage("reframing")            # visuals
    broll = faceless_local.fetch_broll(script.beats, durations, workdir,
                                       log=_relay(stage))
    if check_cancelled:
        check_cancelled()

    stage("captioning")
    final = faceless_local.assemble(script, broll, durations, vo_wav, workdir,
                                    log=_relay(stage), music=False)

    stage("encoding")
    if not final or not os.path.isfile(final):
        raise FacelessError("The narration could not be rendered.")

    return [{
        "path": final,
        "name": _safe_name(script.title or topic),
        "duration": sum(durations),
        "meta": {"title": script.title, "hook": script.hook,
                 "topic": topic, "beats": len(script.beats),
                 # Recorded so the UI can say the visuals are placeholders
                 # rather than letting the customer wonder.
                 "stockFootage": provider_config.feature_available(
                     "stock_footage")},
    }]


def _relay(stage):
    """faceless_local logs progress as free text; the worker wants stages.

    Rather than re-plumb the legacy module, swallow its text into the log and
    let the caller drive stages explicitly."""
    def _log(message):
        log.info("faceless: %s", str(message)[:200])
    return _log


def _safe_name(title: str) -> str:
    base = storage.safe_display_name(f"{title}.mp4")
    return base or "faceless-short.mp4"


KIND = JobKind.faceless
