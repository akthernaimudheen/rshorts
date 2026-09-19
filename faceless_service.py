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
import deepgram_voices
import provider_config
import voice_config
import narration_provider
import job_errors
import job_budget
import render_inputs
import render_trace
import story_quality
import text_budget
import story_draft
import story_style
import story_timeline
import storage
try:
    import narrative_planner_adapter
except ImportError:  # optional Phase 3.9 scaffolding, absent in CI
    narrative_planner_adapter = None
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
    # The catalogue the creator picks from, which depends on who narrates.
    # Showing Piper's bundled voices while the paid provider used a hidden
    # server-wide model meant the selector described a voice the public beta
    # never used.
    paid = narration_provider.configured()
    voices = voice_catalogue()
    usable = voices if paid else [v for v in voice_config.catalogue()
                                  if v["available"]]
    deepgram_ready = narration_provider.configured()
    script_ok = provider_config.feature_available("moment_selection")

    reason = None
    if not usable and not deepgram_ready:
        reason = "voice"
    elif not script_ok:
        reason = "provider"

    # Read at request time, so the creation screen describes the visuals this
    # server will actually produce: checked scenes or not, and whether a shot
    # with no footage gets an AI image or a title card.
    import scene_vision
    import visual_fallback

    return {
        "sceneChecks": scene_vision.enabled(),
        "aiSceneFill": visual_fallback.is_ai_unverified_rescue_enabled(),
        "available": (bool(usable) or deepgram_ready) and script_ok,
        "narrationProvider": "auto" if deepgram_ready else "piper",
        "premiumNarrationIncluded": deepgram_ready,
        "reason": reason,
        # Present even when unusable, so the interface can say WHY rather
        # than showing an empty dropdown.
        "voices": voices,
        "narrationProvider": "deepgram" if paid else "local",
        # True when the provider is pinned, so the interface can say a failure
        # will surface as an error instead of promising a silent fallback that
        # will not happen.
        "providerRequired": narration_provider.provider_required(),
        "defaultVoice": default_voice(),
        "stockFootage": provider_config.feature_available("stock_footage"),
        # Recorded, not hidden: the tool runs in the private beta but its
        # voice is not cleared for commercial use.
        "commercialBlocker": (licence_blocker() or {}).get("blocker"),
        "creditsPerBeat": CREDITS_PER_BEAT,
        "minBeats": MIN_BEATS,
        "maxBeats": MAX_BEATS,
        # The creative menu, with the tuning kept server-side. A client shows
        # the label and sends back the id.
        "styles": story_style.catalogue(),
        # What a NEW draft starts on, which the client then sends back
        # explicitly. Not the same as the fallback a style-less row renders
        # as: that stays classic so existing jobs keep their look, and it is
        # not advertised because nothing new should land on it by accident.
        "defaultStyle": story_style.NEW_DRAFT_STYLE,
        "legacyStyle": story_style.DEFAULT_STYLE,
        # The revision instructions a creator can ask for after reading a
        # draft. Ids only - the wording is server-side.
        "storyDirections": list(story_draft.DIRECTIONS),
        "contentModes": ["realistic", "speculative", "fictional"],
        # Whether a style that scores its videos has real music to score them
        # with. False means the bed is the development one, which is a fact an
        # operator needs before publishing anything.
        "licensedMusic": _music_ready(),
    }


def _music_ready() -> bool:
    try:
        import music_catalog
        return music_catalog.production_ready()
    except Exception:
        return False


def available_voices() -> list:
    """The narrators a creator may actually choose.

    Which catalogue this is depends on who narrates. When the paid provider is
    configured these are its voices; otherwise they are the locally permitted
    ones. The interface used to show Piper's bundled voices while paid
    narration silently used a server-wide model, so the selector described a
    voice the public beta never used and the voice it did use was invisible.
    """
    if narration_provider.configured():
        return [entry["id"] for entry in deepgram_voices.catalogue()]
    return voice_config.available_voices()


def voice_catalogue() -> list:
    """The full descriptions the interface renders."""
    if narration_provider.configured():
        return deepgram_voices.catalogue()
    # Local testing only. The FULL catalogue, not just what is usable, so the
    # interface can say why a voice is unavailable instead of showing an empty
    # dropdown - being told to set PIPER_ENABLED is actionable, "no voices" is
    # not. Marked so a private test voice is never presented as a product
    # choice.
    return [{**entry, "localTestOnly": True,
             "default": entry["id"] == voice_config.default_voice()}
            for entry in voice_config.catalogue()]


def default_voice() -> str:
    if narration_provider.configured():
        return deepgram_voices.default_voice()
    return voice_config.default_voice()


def validate_request(*, topic: str, beats, voice: str, style: str = "",
                     content_mode: str = "realistic", script: dict | None = None,
                     stale_beats=None) -> dict:
    """Everything that can be rejected before a credit is reserved.

    Check the provider and selected voice's environment, model and executable
    before creating a job or reserving credits.

    `script` is an approved story from a draft. When present it is snapshotted
    onto the job and its beat count - not the requested one - decides the
    price, because that is the number of scenes actually rendered. It is passed
    in by the API from the server's own draft table; it is never a field a
    client can populate.
    """
    if not provider_config.feature_available("moment_selection"):
        raise FacelessError(
            "Script generation is unavailable right now. Please try later.")

    # An omitted voice means "whatever this server narrates with", resolved
    # here rather than by whichever caller happens to be asking. The API's
    # request model used to default it to a LOCAL voice name, which is never a
    # valid answer once the paid provider is configured - so a request that
    # simply left the field out was rejected with "Choose one of: Aries,
    # Thalia, …", while the dashboard worked because it always sends one.
    voice = (voice or "").strip() or default_voice()

    # Snapshotted like the voice, and for the same reason: a style change must
    # not re-shape a video already queued. An unknown name falls back rather
    # than failing - the styles are a creative menu, not a contract, and
    # refusing a render over a typo in one is the wrong trade.
    chosen_style = story_style.get(style)
    mode = str(content_mode or "realistic").strip().lower()
    if mode not in ("realistic", "speculative", "fictional"):
        mode = "realistic"

    # An approved story sets the beat count, because that is how many scenes
    # will be rendered and therefore what the job costs. Taking the requested
    # number instead would let a seven-beat story be charged as three.
    approved = dict(script) if script else None
    if approved:
        counted = clamp_beats(len(approved.get("beats") or []))
        extra = {"script": approved, "beats": counted,
                 "staleBeats": sorted(set(int(index)
                                          for index in (stale_beats or [])))}
    else:
        extra = {"beats": clamp_beats(beats)}
    # Snapshot the planner mode/version with the job. The default remains
    # legacy, and queued jobs do not silently change when operators roll a new
    # planner version later.
    if narrative_planner_adapter is not None:
        extra.update(narrative_planner_adapter.snapshot_params())

    if narration_provider.configured():
        # Paid narration: the voice is a key from the server-side catalogue,
        # never a provider model id from the request.
        chosen = deepgram_voices.normalise(voice)
        if chosen is None:
            raise FacelessError(
                "Choose one of: "
                + ", ".join(entry["label"]
                            for entry in deepgram_voices.catalogue()) + ".")
        return {"topic": clean_topic(topic),
                # Snapshotted at creation. A later change to the default must
                # not silently re-voice a job already sitting in the queue.
                "providerVoice": chosen,
                "providerVoiceModel": deepgram_voices.model_for(chosen),
                "voice": voice_config.default_voice(),
                "style": chosen_style.name, "contentMode": mode, **extra}

    # Local voice path, for development and private testing. The gate carries
    # its own reason, so a tester is told to set PIPER_ENABLED rather than
    # just "unavailable", and production refuses an unverified voice
    # regardless of any other setting.
    refusal = narration_provider.narration_refusal(voice)
    if refusal:
        raise FacelessError(refusal)

    return {"topic": clean_topic(topic), "voice": voice,
            "style": chosen_style.name, "contentMode": mode, **extra}


def _unresolved_scene_metadata(attribution: list[dict]) -> list[dict]:
    """Serialize every review-required shot into the export contract."""
    return [
        {"beat": entry.get("beat"),
         "shot": entry.get("shot", 1),
         "query": entry.get("query"),
         "state": entry.get("verificationState", "uninspected"),
         "status": entry.get("verificationStatus", "unverified_not_inspected"),
         "forcedFallback": bool(entry.get("forcedFallback")),
         "rejectedBefore": entry.get("rejectedBefore", 0),
         "reason": entry.get("verificationReason"),
         "explanation": entry.get("reviewReason")}
        for entry in attribution if entry.get("needsReview")
    ]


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
    # The paid narrator snapshotted when the job was created. Absent on jobs
    # made before voice selection existed, which then narrate on the operator
    # default exactly as they did before - the point of reading it from params
    # rather than resolving it here is that a queued job keeps the voice its
    # creator chose even if the default moves underneath it.
    import faceless_local
    import perf_timer
    perf_timer.start("total")

    stage("validating")
    if not topic:
        raise FacelessError("This job has no topic.")
    refusal = narration_provider.narration_refusal(voice)
    if refusal:
        raise FacelessError(f"Narration unavailable: {refusal}")

    # The creative style, snapshotted on the job the same way the voice is.
    # A style change must not re-shape a video already sitting in the queue.
    style = story_style.get(params.get("style"))
    content_mode = str(params.get("contentMode") or "realistic")

    perf_timer.start("script")
    stage("selecting")            # script generation
    # The text provider's free tier is a shared daily pool, and it had no
    # per-user accounting at all - so one account's renders took the whole
    # day's allowance and every other user's script generation failed until
    # the window rolled. The narration provider has had this ceiling since it
    # was built; this gives the text side the same one.
    meter = None
    if db is not None and getattr(job, "user_id", None):
        from sqlalchemy.orm import sessionmaker
        meter = text_budget.Meter(
            sessionmaker(bind=db.get_bind(), expire_on_commit=False),
            job.user_id, getattr(job, "id", None), log=_relay(stage))
    try:
        approved = params.get("script")
        if approved:
            # The creator read this story and approved it. Rewriting it here
            # would render something they never saw - which is the entire
            # failure the draft step exists to prevent - so the approved script
            # is used as it stands and no text provider is called at all.
            #
            # Re-validated rather than trusted: it came from our own table, but
            # a schema check on the way out of storage costs nothing and is the
            # difference between a clear error and a crash halfway through a
            # render if the shape ever changes underneath it.
            script = faceless_local._Script.model_validate(approved)
            _relay(stage)(f"📝 Approved story — {style.label}, "
                          f"{len(script.beats)} beats")
            stale = list(params.get("staleBeats") or [])
            if stale:
                _relay(stage)(
                    "   ✏️ edited since it was written: beats "
                    + ", ".join(str(index) for index in stale)
                    + " — footage found and checked fresh")
        else:
            script = faceless_local.write_script(topic, beats,
                                                 log=_relay(stage),
                                                 style=style,
                                                 content_mode=content_mode,
                                                 meter=meter)
    except text_budget.TextBudgetExceeded as exc:
        # A limit, not a fault. The creator is told what happened and when it
        # clears, and no credits are settled for a job that never started.
        raise FacelessError(exc.message()) from None
    # Scored before a single credit of narration or a single vision call is
    # spent. The number does not gate the render - a merely flat story is
    # still a video, and refusing to make one helps nobody - but it is
    # recorded, so a weak result can be explained rather than guessed at.
    quality = story_quality.score(script, style)
    _relay(stage)(f"   📊 {quality.summary()}")
    for note in quality.notes[:6]:
        _relay(stage)(f"      · {note}")
    if check_cancelled:
        check_cancelled()

    perf_timer.end("script")
    perf_timer.start("voice")
    stage("transcribing")         # narration synthesis
    narration = []
    context = None
    if db is not None and getattr(job, "user_id", None) and getattr(job, "id", None):
        from sqlalchemy.orm import sessionmaker
        context = narration_provider.Context(job.user_id, job.id,
            sessionmaker(bind=db.get_bind(), expire_on_commit=False))
    # Roles, pace and pauses decided before anything is spoken, so the reveal
    # is read slower than the hook and the silence after it is longer.
    beat_plan = story_timeline.plan(script, style)
    vo_wav, durations = faceless_local.synth_voice(
        script.beats, voice, workdir, log=_relay(stage),
        provider_voice=provider_voice,
        # From the style rather than hardcoded. Faceless shorts read flat on
        # the standard preset, so "energetic" was applied to all of them - but
        # a style whose character is deep and unhurried cannot be delivered at
        # eight per cent above the narrator's natural speed, and a real render
        # came out at roughly 225 words a minute against a 148 target. The
        # classic style still gets "energetic", so nothing existing changes.
        delivery=style.delivery,
        beat_plan=beat_plan,
        narration_context=context, narration_metadata=narration)
    # The master clock, built from the narration that actually exists rather
    # than from what the style asked for. Everything after this - picture,
    # music, effects, captions - reads these times instead of computing its
    # own, which is what stops four layers each choosing a different climax.
    timeline = story_timeline.measure(beat_plan, durations, style)
    _relay(stage)(f"   🎞️ {timeline.summary()}")
    fits, why = story_timeline.fits_duration(timeline, style)
    if not fits:
        _relay(stage)(f"   ⏱️ {why}")
    if check_cancelled:
        check_cancelled()

    perf_timer.end("voice")
    stage("reframing")            # visuals
    # One ceiling for the whole render. Every limit before this was per shot,
    # and per-shot limits compose into no limit at all: the first production
    # job with verification on could legitimately make forty-eight vision
    # calls with every individual bound respected. Reaching the ceiling stops
    # INSPECTION, not the render - the remaining scenes ship honestly
    # unverified, because failing a job over a ceiling would throw away
    # everything already paid for.
    budget = job_budget.JobBudget.from_env()
    planner_config = (narrative_planner_adapter.config_from_params(params)
                      if narrative_planner_adapter is not None else None)
    
    # Transcription moved here from assemble to inform visual planning
    _relay(stage)("   💬 timing captions (whisper ASR alignment)...")
    transcript = None
    try:
        import transcribe_backends
        asr_res = transcribe_backends.transcribe_media(vo_wav)
        if asr_res and asr_res.get("segments") and any(s.get("words") for s in asr_res["segments"]):
            transcript = asr_res
            _relay(stage)("   ✅ whisper aligned exact word timestamps for voiceover")
    except Exception as asr_err:
        _relay(stage)(f"   ⚠️ Whisper alignment fallback ({asr_err})")

    shots = faceless_local.fetch_broll(
        script.beats, durations, workdir, log=_relay(stage), shots=True,
        planner_config=planner_config, transcript=transcript,
        # The world the story lives in. Every clip is judged on whether it
        # BELONGS here, not only on whether it matches the words: a busy
        # airport is a genuine "crowded hallway" and has no place in a
        # hospital story.
        context=getattr(script, "story_context", "") or "",
        budget=budget,
        # Real progress inside the longest stage. Scene building on a cinematic
        # short is seven beats of retrieval and vision checks - twenty minutes
        # on a bad day - and it used to hold one number for all of it, which
        # reads as a frozen render however hard the process is working.
        on_progress=lambda done, total: stage(f"reframing {done}/{total}"))
    broll = [shot["path"] for shot in shots]
    attribution = [shot["provenance"] for shot in shots]
    faceless_local.stock_media.write_attributions(workdir, attribution)

    # Scene review is a VIDEO-level fact derived from the shots. If any shot
    # was rejected or never inspected then nobody has confirmed this video,
    # and the creator needs to be told which scenes rather than left to guess.
    # The draft stays playable: an unverified scene is a reason to look, not a
    # reason to withhold the work.
    unresolved = [entry for entry in attribution if entry.get("needsReview")]

    # Only for an export that will be held. A clean render is deliverable
    # immediately and will never be re-rendered, so retaining its narration
    # would be storing customer audio for no reason at all.
    if unresolved:
        render_inputs.save(job.id, workdir=workdir, script=script,
                           durations=durations, shots=shots, log=_relay(stage))

    if check_cancelled:
        check_cancelled()

    perf_timer.start("FFmpeg and encoding")
    stage("captioning")
    # Several shots may sit inside one narration beat, so the picture is
    # driven by the shot list rather than the per-beat durations. The total
    # length is identical either way, so narration and captions are unchanged.
    final = faceless_local.assemble(script, broll, durations, vo_wav, workdir,
                                    log=_relay(stage), music=True,
                                    shot_list=shots,
                                    timeline=timeline, style=style)

    stage("encoding")
    if not final or not os.path.isfile(final):
        raise FacelessError("The narration could not be rendered.")
        
    perf_timer.end("FFmpeg and encoding")
    perf_timer.end("total")
    perf_timer.report(log_fn=_relay(stage))

    return [{
        "path": final,
        "name": _safe_name(script.title or topic),
        "duration": sum(durations),
        "meta": {"title": script.title, "hook": script.hook,
                 "topic": topic, "beats": len(script.beats),
                 "narrated": True,
                 # What the creator picked, and what actually spoke. They are
                 # the same unless something fell back, and a viewer of the
                 # export should be able to tell.
                 "voice": _spoken_voice_label(narration, provider_voice, voice),
                 "selectedVoice": provider_voice or voice,
                 "selectedVoiceLabel": (
                     deepgram_voices.label_for(provider_voice)
                     if provider_voice else voice),
                 "narrationProvider": (
                     "deepgram" if narration and all(
                         item.get("provider") == "deepgram" for item in narration)
                     else "local"),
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
                      # The flat form, so a consumer cannot read a forced
                      # fallback as an approved pick by checking one field.
                      "status": entry.get("verificationStatus",
                                          "unverified_not_inspected"),
                      "forcedFallback": bool(entry.get("forcedFallback")),
                      "rejectedBefore": entry.get("rejectedBefore", 0),
                      "reason": entry.get("verificationReason"),
                      "explanation": entry.get("reviewReason")}
                     for entry in attribution if entry.get("needsReview")],
                 # What this render actually spent. Kept with the export
                 # because the render directory is deleted and the question
                 # "what did that job cost" is asked afterwards, not during.
                 "renderBudget": budget.snapshot(),
                 "narrativePlanner": {
                     "mode": planner_config.mode,
                     "version": planner_config.version,
                 },

                 # --- story --------------------------------------------- #
                 "style": style.name,
                 "styleLabel": style.label,
                 "contentMode": script.content_mode or content_mode,
                 "headline": script.headline,
                 "retentionLine": script.retention_line,
                 "hookArchetype": script.hook_archetype,
                 "storyQuality": quality.as_dict(),
                 "storyTimeline": timeline.as_dict(),
                 "durationFitsStyle": fits,
                 # What actually came out of the mixer, including whether the
                 # bed was a licensed track or the development one - a video
                 # scored with a synthetic bed is not ready to publish and the
                 # export has to be able to say so.
                 "audioMix": _audio_report(faceless_local),
                 },
    }]


def _spoken_voice_label(narration, provider_voice, local_voice) -> str:
    """The voice that actually produced the audio.

    Reported from the narration receipts rather than from what was requested,
    because those are different facts and only one of them is what the
    listener hears.
    """
    if narration and all(item.get("provider") == "deepgram"
                         for item in narration):
        return deepgram_voices.label_for(provider_voice) if provider_voice \
            else str((narration[0] or {}).get("model") or "provider default")
    return local_voice


def _audio_report(faceless_local) -> dict:
    """What the mixer did, read back off the assembler.

    `assemble` returns a path, as every caller expects, so the report is left
    on the function that produced it rather than widening a return type that
    a dozen call sites unpack. Cleared as it is read: a stale report from the
    previous render attached to this one would be worse than none.
    """
    report = getattr(faceless_local._finish_assembly, "last_audio_report", None)
    try:
        faceless_local._finish_assembly.last_audio_report = None
    except Exception:
        pass
    if not isinstance(report, dict):
        return {}
    return {key: value for key, value in report.items() if key != "path"}


def _relay(stage):
    """faceless_local logs progress as free text; the worker wants stages.

    Rather than re-plumb the legacy module, swallow its text into the log and
    let the caller drive stages explicitly.

    Progress narration is capped at 200 characters, because a runaway line
    from deep in the pipeline should not fill a log. A structured trace is
    not narration: it is a single JSON object written to be read back, and
    the cap was slicing every one of them mid-object at exactly 201
    characters - the records were being written, persisted, and were
    unparseable. Bounded by construction anyway, so they get the redactor's
    own limit instead of a display cap.
    """
    def _log(message):
        text = job_errors.redact(str(message)) or ""
        clean = text.lower()
        if "timing captions" in clean:
            try:
                stage("captioning 1/3")
            except Exception:
                pass
        elif "bed:" in clean or "mix:" in clean:
            try:
                stage("captioning 2/3")
            except Exception:
                pass
        elif "burning subtitles" in clean:
            try:
                stage("captioning 3/3")
            except Exception:
                pass
        structured = text.startswith((render_trace.SHOT_MARKER,
                                      render_trace.JOB_MARKER))
        log.info("faceless: %s", text if structured else text[:200])
    return _log


def _safe_name(title: str) -> str:
    base = storage.safe_display_name(f"{title}.mp4")
    return base or "faceless-short.mp4"


KIND = JobKind.faceless
