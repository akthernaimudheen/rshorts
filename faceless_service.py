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
import voice_config
import narration_provider
import job_errors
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
    """Why this tool cannot be SOLD, if it cannot.

    Distinct from whether it can RUN. Amy is enabled for private testing, so
    the tool runs; its voice is still commercially unverified, so the blocker
    stays recorded and the interface keeps saying so. Conflating "usable in a
    private beta" with "cleared to sell" is the mistake this separation
    exists to prevent."""
    return product_config.licence_blocked("faceless_video")


def describe_capability() -> dict:
    """What this tool can actually do right now.

    Surfaced to the client so the UI can be honest before the user spends a
    credit, rather than explaining afterwards."""
    voices = voice_config.catalogue()
    usable = [v for v in voices if v["available"]]
    deepgram_ready = narration_provider.configured()
    script_ok = provider_config.feature_available("moment_selection")

    reason = None
    if not usable and not deepgram_ready:
        reason = "voice"
    elif not script_ok:
        reason = "provider"

    return {
        "available": (bool(usable) or deepgram_ready) and script_ok,
        "narrationProvider": "auto" if deepgram_ready else "piper",
        "premiumNarrationIncluded": deepgram_ready,
        "reason": reason,
        # Present even when unusable, so the interface can say WHY rather
        # than showing an empty dropdown.
        "voices": voices,
        "defaultVoice": voice_config.default_voice(),
        "stockFootage": provider_config.feature_available("stock_footage"),
        # Recorded, not hidden: the tool runs in the private beta but its
        # voice is not cleared for commercial use.
        "commercialBlocker": (licence_blocker() or {}).get("blocker"),
        "creditsPerBeat": CREDITS_PER_BEAT,
        "minBeats": MIN_BEATS,
        "maxBeats": MAX_BEATS,
    }


def available_voices() -> list:
    """Voices that may actually be used right now.

    Delegates to voice_config so exactly one module decides. A model file on
    disk is necessary but not sufficient: possessing the weights is not
    permission to use them."""
    return voice_config.available_voices()


def validate_request(*, topic: str, beats, voice: str) -> dict:
    """Everything that can be rejected before a credit is reserved.

    Check the provider and selected voice's environment, model and executable
    before creating a job or reserving credits.
    """
    if not provider_config.feature_available("moment_selection"):
        raise FacelessError(
            "Script generation is unavailable right now. Please try later.")

    # The voice gate carries its own reason, so a tester is told to set
    # PIPER_ENABLED rather than just "unavailable". In production with an
    # unverified voice this refuses regardless of any other setting.
    refusal = narration_provider.narration_refusal(voice)
    if refusal:
        raise FacelessError(refusal)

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
    refusal = narration_provider.narration_refusal(voice)
    if refusal:
        raise FacelessError(f"Narration unavailable: {refusal}")

    stage("selecting")            # script generation
    script = faceless_local.write_script(topic, beats, log=_relay(stage))
    if check_cancelled:
        check_cancelled()

    stage("transcribing")         # narration synthesis
    narration = []
    context = None
    if db is not None and getattr(job, "user_id", None) and getattr(job, "id", None):
        from sqlalchemy.orm import sessionmaker
        context = narration_provider.Context(job.user_id, job.id,
            sessionmaker(bind=db.get_bind(), expire_on_commit=False))
    vo_wav, durations = faceless_local.synth_voice(
        script.beats, voice, workdir, log=_relay(stage),
        # Faceless shorts read flat on the default preset - a level pace with
        # long gaps. Scoped to this tool: ranking videos and the clip
        # generator are unaffected.
        # Conversational rather than energetic: varied cadence and per-beat
        # pacing, so a reveal slows and a setup does not.
        delivery="conversational",
        narration_context=context, narration_metadata=narration)
    if check_cancelled:
        check_cancelled()

    stage("reframing")            # visuals
    shots = faceless_local.fetch_broll(
        script.beats, durations, workdir, log=_relay(stage), shots=True,
        # The world the story lives in. Every clip is judged on whether it
        # BELONGS here, not only on whether it matches the words: a busy
        # airport is a genuine "crowded hallway" and has no place in a
        # hospital story.
        context=getattr(script, "story_context", "") or "")
    broll = [shot["path"] for shot in shots]
    attribution = [shot["provenance"] for shot in shots]
    faceless_local.stock_media.write_attributions(workdir, attribution)

    # Scene review is a VIDEO-level fact derived from the shots. If any shot
    # was rejected or never inspected then nobody has confirmed this video,
    # and the creator needs to be told which scenes rather than left to guess.
    # The draft stays playable: an unverified scene is a reason to look, not a
    # reason to withhold the work.
    unresolved = [entry for entry in attribution if entry.get("needsReview")]

    if check_cancelled:
        check_cancelled()

    stage("captioning")
    # Several shots may sit inside one narration beat, so the picture is
    # driven by the shot list rather than the per-beat durations. The total
    # length is identical either way, so narration and captions are unchanged.
    final = faceless_local.assemble(script, broll, durations, vo_wav, workdir,
                                    log=_relay(stage), music=False,
                                    shot_list=shots)

    stage("encoding")
    if not final or not os.path.isfile(final):
        raise FacelessError("The narration could not be rendered.")

    return [{
        "path": final,
        "name": _safe_name(script.title or topic),
        "duration": sum(durations),
        "meta": {"title": script.title, "hook": script.hook,
                 "topic": topic, "beats": len(script.beats),
                 "narrated": True, "voice": voice,
                 "voiceCommercialStatus": ("provider_terms" if narration and
                     all(item["provider"] == "deepgram" for item in narration)
                     else voice_config.VOICES[voice]["commercial_status"]),
                 "narration": narration, "syntheticNarration": True,
                 # Retained with the private export after the temporary render
                 # directory is removed, and exposed by the owner-scoped API.
                 "attribution": attribution,
                 # Recorded so the UI can say the visuals are placeholders
                 # rather than letting the customer wonder.
                 "stockFootage": provider_config.feature_available(
                     "stock_footage"),
                 "needsSceneReview": bool(unresolved),
                 "unresolvedScenes": [
                     {"beat": entry.get("beat"),
                      "shot": entry.get("shot", 1),
                      "query": entry.get("query"),
                      "state": entry.get("verificationState", "uninspected"),
                      "reason": entry.get("verificationReason"),
                      "explanation": entry.get("reviewReason")}
                     for entry in unresolved]},
    }]


def _relay(stage):
    """faceless_local logs progress as free text; the worker wants stages.

    Rather than re-plumb the legacy module, swallow its text into the log and
    let the caller drive stages explicitly."""
    def _log(message):
        log.info("faceless: %s", job_errors.redact(str(message))[:200])
    return _log


def _safe_name(title: str) -> str:
    base = storage.safe_display_name(f"{title}.mp4")
    return base or "faceless-short.mp4"


KIND = JobKind.faceless
