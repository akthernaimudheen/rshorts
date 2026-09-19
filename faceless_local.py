"""faceless_local.py — a topic becomes a faceless vertical short, fully local + free.

No camera, no paid API. The pipeline:

  1. Script   — llm_backend (Groq/Gemini free tier) turns the topic into N beats,
                each { narration, visual_query }.
  2. Voice    — Piper TTS (CPU, bundled voices in assets/piper_voices/) renders
                one wav per beat; we measure each and concat into one vo.wav.
  3. Timings  — transcribe_backends.transcribe_media() runs faster-whisper on the
                vo.wav to get word-level timings for the captions.
  4. B-roll   — Pexels (then Pixabay) portrait stock video per visual_query,
                cached under assets/stock_cache/. No key -> generated gradient
                cards, so the pipeline still produces a video.
  5. Assemble — ffmpeg: each beat's footage is filled to 1080x1920 with a slow
                Ken Burns push, cut to its narration length, concatenated; vo.wav
                is muxed, an optional music bed is ducked under it, and the
                karaoke captions from subtitles.py are burned in.

Public entry point: generate_faceless_short().
"""

import glob
import json
import math
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from pydantic import BaseModel, Field, ValidationError

import llm_backend
import query_rewrite
import render_trace
import story_captions
import story_overlay
import story_style
import scene_vision
import stock_media
import visual_intelligence
import visual_fallback
# Phase 3.9 scaffolding was never committed; both modules are optional and
# the pipeline runs the legacy query path whenever they are absent (they are
# also hard-disabled in production). Tests import this module directly, so
# the imports must not raise at collection time.
try:
    import narrative_planner_adapter
except ImportError:
    narrative_planner_adapter = None
try:
    import visual_planner_provider
except ImportError:
    visual_planner_provider = None
import subtitles as _subs
from ffmpeg_utils import (METADATA_SCRUB, QUALITY, QUALITY_FAST, audio_encode_args,
                          escape_filter_value, video_encode_args)

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
VOICES_DIR = os.path.join(REPO_DIR, "assets", "piper_voices")
STOCK_CACHE = os.environ.get("STOCK_CACHE_DIR") or os.path.join(REPO_DIR, "assets", "stock_cache")
MUSIC_DIR = os.path.join(REPO_DIR, "assets", "music")

FPS = 30
W, H = 1080, 1920

# Stills reach the assembler whenever no provider had video for a beat -
# Openverse and Wikimedia contribute mostly photographs. They become Ken Burns
# segments, and they must not be fed to -stream_loop.
_STILL_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif",
                   ".tiff"}

# Faceless narration needs a quiet caption treatment. Keep the clip generator's
# animated preset unchanged; only colour changes within a faceless phrase.
FACELESS_CAPTION_STYLE = {
    **_subs.AUTO_CAPTION_STYLE,
    "font_name": "DejaVu Sans",
    "font_size": 18,
    "border_width": 1,
    "highlight_color": "#F4D77A",
    "effect": "none",
    "uppercase": False,
    "max_chars": 30,
    "max_duration": 2.4,
}

# The new delivery is opt-in until the creator approves a sample. Ranking keeps
# the existing timing contract, including its minimum video-slot durations.
VOICE_DELIVERIES = {
    "standard": {"length_scale": 1.0, "sentence_silence": 0.2, "pause": 0.35},
    "calm": {"length_scale": 1.06, "sentence_silence": 0.16, "pause": 0.18},
    # Faceless shorts, where a level read is the complaint. length_scale below
    # 1.0 speeds Piper up; 0.94 is roughly six per cent quicker, which reads as
    # conversational rather than rushed. Deliberately not lower - past about
    # 0.90 the consonants start to smear and it sounds sped-up rather than
    # energetic.
    #
    # The gaps close more than the speed does. Most of the flatness in a
    # synthetic read is dead air between sentences and after each beat, not
    # the words themselves, so sentence_silence and pause tighten
    # proportionally further than length_scale.
    "energetic": {"length_scale": 0.94, "sentence_silence": 0.1, "pause": 0.2},
    # The unhurried read a cinematic style needs. Above 1.0 slows Piper down,
    # which is the opposite direction from "energetic" and the point: the
    # paid narrator measures 247 words a minute on that preset, and a story
    # built to withhold cannot be delivered at a newsreader's pace.
    "documentary": {"length_scale": 1.10, "sentence_silence": 0.24,
                    "pause": 0.40},
}


def faceless_audio_args():
    """Use one explicit delivery format after loudness normalisation."""
    return [*audio_encode_args(), "-ar", "48000", "-b:a", "128k"]

# Bundled Piper voices (name -> onnx filename). Add more by dropping the
# <voice>.onnx + <voice>.onnx.json pair into assets/piper_voices/.
VOICES = {
    "amy": "en_US-amy-medium.onnx",       # warm female narrator
    "hfc_male": "en_US-hfc_male-medium.onnx",  # neutral male narrator
}


# --------------------------------------------------------------------------- #
# 1. Script
# --------------------------------------------------------------------------- #

class _Beat(BaseModel):
    narration: str = Field(description="One or two spoken sentences for this beat.")
    visual_query: str = Field(
        description="2-4 word stock-footage search, concrete and filmable "
                    "(e.g. 'city traffic timelapse', 'hands typing laptop').")
    visual_alternatives: list[str] = Field(
        default_factory=list,
        description="Exactly two fallbacks, each BROADER than the last. The "
                    "second must be a common subject a stock library is "
                    "certain to have (e.g. 'ocean waves', 'city street').")
    visual_shots: list[str] = Field(
        default_factory=list,
        description="2-4 sequential physical camera scenes tracking chronological sentences within this beat (e.g. ['dark city blackout', 'frost ice window timelapse', 'frozen trees winter forest']).")
    # What has to be TRUE of the footage, as opposed to what to type into a
    # stock library. A query finds candidates; this decides whether one of
    # them actually illustrates the line.
    must_show_subject: str = Field(
        default="",
        description="Who or what must be visible, e.g. 'a doctor and a patient'.")
    must_show_action: str = Field(
        default="",
        description="What must be happening on screen, e.g. 'the doctor "
                    "examining the patient'. Leave empty when the beat needs "
                    "only a mood or a place rather than a specific action.")
    must_show_setting: str = Field(
        default="",
        description="The world the footage has to be in, e.g. 'a hospital or "
                    "emergency care environment'. A correct action in the "
                    "wrong place is still wrong.")
    forbidden_substitutions: list[str] = Field(
        default_factory=list,
        description="Up to three plausible wrong answers a stock library "
                    "would return for this query and that must be rejected, "
                    "e.g. ['airport terminal', 'dental surgery', 'office'].")

    # --- story-style fields ------------------------------------------------
    # All optional with defaults, so a script written without a style
    # validates unchanged and every existing caller keeps working. A style
    # fills them in; the classic path leaves them empty and nothing reads them.
    #
    # Descriptions here are deliberately terse. The schema is sent with EVERY
    # request, and the prompt already explains each field properly - the two
    # together pushed a seven-beat request over Groq's free-tier limit of
    # eight thousand tokens a minute and failed five renders in a row. A
    # description is a reminder, not the instruction.
    visual_scale: str = Field(
        default="", description="Rung on this topic's scale ladder.")
    visual_mode: str = Field(
        default="", description="literal, conceptual or metaphorical.")
    emphasis: list[str] = Field(
        default_factory=list,
        description="Up to 3 words from this narration, copied exactly.")

    def visual_queries(self, shot_index: int | None = None) -> list[str]:
        if shot_index is not None and self.visual_shots:
            chosen = self.visual_shots[shot_index % len(self.visual_shots)]
            other_shots = [s for s in self.visual_shots if s != chosen]
            queries = [chosen] + other_shots + [self.visual_query, *self.visual_alternatives]
        elif shot_index is not None:
            base = [self.visual_query, *self.visual_alternatives]
            idx = shot_index % len(base) if base else 0
            queries = base[idx:] + base[:idx]
        else:
            queries = [self.visual_query, *self.visual_alternatives]
        out = []
        for query in queries:
            query = " ".join(str(query or "").split())[:100]
            if query and query.lower() not in {item.lower() for item in out}:
                out.append(query)
            if len(out) == 3:
                break
        return out


class _Script(BaseModel):
    title: str
    hook: str = Field(description="A 3-6 word on-screen hook for the first frame.")
    # One sentence naming the world this story lives in. Passed to the scene
    # checker so a clip is judged on whether it BELONGS here, not only on
    # whether it matches the words: a busy airport is a genuine "crowded
    # hallway" and has no place in a hospital story.
    story_context: str = Field(
        default="",
        description="One sentence describing the setting and domain of the "
                    "whole video, e.g. 'emergency medicine inside a hospital'.")
    beats: list[_Beat]

    # --- story-style fields ------------------------------------------------
    # Terse for the same reason as the beat fields: the schema is sent on
    # every request and the prompt already explains each of these.
    headline: str = Field(
        default="", description="5-10 words held on screen all video.")
    retention_line: str = Field(
        default="", description="Optional short bottom line, or empty.")
    content_mode: str = Field(
        default="realistic",
        description="realistic, speculative or fictional.")
    visual_scales: list[str] = Field(
        default_factory=list,
        description="5-7 scale rungs for this topic, closest to widest.")
    hook_archetype: str = Field(
        default="", description="Which opening structure was used.")


def write_script(topic: str, beats: int, log=print, *, style=None,
                 content_mode: str = "realistic", meter=None,
                 direction: str = "") -> _Script:
    """Topic to script. With a style, a story; without one, exactly as before.

    The style path builds its brief from the style profile - roles per beat,
    an opening archetype chosen for the topic, a scale ladder for the picture
    and a reveal that reframes the hook. The classic path is the original
    prompt, unchanged, because it still renders every existing job and there
    is no reason to move those.
    """
    if style is not None and getattr(style, "role_profiles", None):
        return _write_styled(topic, beats, style, content_mode, log,
                             meter=meter, direction=direction)
    # `direction` is a story-control revision and belongs to the styled brief.
    # The classic prompt has no revision section, and bolting one on would
    # change output for every existing job - so it is ignored here rather than
    # half-honoured.
    log(f"📝 Scripting '{topic}' ({beats} beats)...")
    prompt = f"""You write tight, punchy faceless short-form video scripts (TikTok / YT Shorts / Reels).

TOPIC: {topic}

Write EXACTLY {beats} beats.

STORY SHAPE

- Beat 1 is the hook. Open a gap in one sentence and start already inside the
  interesting part. No throat-clearing: not "in this video", not "have you
  ever wondered", not "let me explain".
- Every middle beat moves the story on. Cause, then consequence, then the turn
  the viewer did not expect. If a beat could be deleted and nothing would be
  lost, it is filler - replace it with something that changes what the viewer
  understands.
- The LAST beat has two jobs, in this order.
    1. Pay off the hook. Answer the thing you opened with, plainly and
       completely.
    2. Then leave a door open: name the bigger, stranger or more specific
       thing this connects to that you did NOT cover, so the viewer feels
       there is more of this worth watching.
  Do not withhold the answer to manufacture a cliffhanger - that reads as a
  cheat and it is the wrong instinct. Satisfy the question first, then reveal
  it was a doorway.
    Weak:   "And that is why triage saves lives."
    Right:  "That is why triage saves lives. Though nobody agrees what happens
             when two people arrive with the same score."
- No "like and subscribe", no "let me know in the comments", no summary of
  what the viewer just watched.

WRITING FOR A SPEAKING VOICE

A synthetic narrator reads this aloud. It cannot act, and it cannot stress a
word in the middle of a sentence. Write so it does not have to.

- Short clauses. A sentence needing a breath in the middle will not get one.
- Vary the length on purpose. Three medium sentences in a row flatten into a
  drone. A four-word sentence straight after a long one lands hard.
- Put the important word at the END of its clause. The end of a phrase carries
  emphasis for free; the middle carries none.
- Contractions and spoken words: "it's", "doesn't", "they'll". Written-register
  connectives - "moreover", "additionally", "furthermore", "thus" - sound wrong
  out loud.
- Write numbers and symbols as words: "twenty", not "20"; "per cent", not "%".
  No abbreviations, no parentheses, no semicolons, nothing you would have to
  spell out.
- One rhetorical question per script, in beat 1 only. A second one nags.

- Each narration is 1-2 sentences, ~12-28 words.

VISUAL SEARCHES - this is where most scripts fail, so read carefully.

Stock libraries index footage by plain physical subjects. They have "rain
window night". They have nothing at all for "uncertainty", "opportunity",
"the future of work" or any other abstraction. A query that names an idea
instead of an object returns zero results and the beat ends up as a blank
coloured card.

- Every query names something a camera can point at: a person doing a thing,
  a place, an object, weather, an animal, a machine.
- Shape it as subject + action or subject + setting. Two to four words.
  Good: "hands kneading dough", "empty subway platform", "storm clouds
  timelapse", "surfer paddling out".
  Useless: "innovation", "feeling stuck", "data insights", "growth mindset".
- No adjectives of mood or judgement. "lonely" and "inspiring" are not
  filmable; "man alone on bench" is.
- Avoid text, logos, charts, screenshots and recognisable brands.
- Prefer motion: timelapse, aerial, slow motion, handheld.

- visual_alternatives is a BROADENING LADDER, not three synonyms. Each step
  trades specificity for the near-certainty of a match:
    visual_query        the precise shot you actually want
    alternative 1       the same idea, different subject or camera
    alternative 2       a broad, common subject that always exists
  Example for a beat about ocean plastic:
    "plastic bottle floating underwater" / "diver collecting rubbish" /
    "ocean waves"
  The last one is deliberately generic. It is the safety net.

- story_context is one sentence naming the world the whole video lives in.
  Every clip is judged against it. "emergency medicine inside a hospital",
  "home baking in a domestic kitchen".

- must_show_setting is the world THIS beat must be in, and it is checked
  separately from the action. This is where plausible wrong answers get
  caught. A stock search for "crowded hallway" returns a busy airport, which
  genuinely is a crowded hallway and belongs in no hospital story. A search
  for "analysing patient data" returns a dental surgery, which genuinely is
  analysing patient data and is not emergency care. Both were accepted at full
  confidence before this field existed.

- forbidden_substitutions lists up to three plausible wrong answers a stock
  library would return for YOUR query. Think about what the words could
  innocently mean somewhere else, and name those places.

- must_show_subject and must_show_action state what has to be TRUE of the
  footage, not what to search for. A keyword search cannot tell a hospital
  corridor from a doctor examining a patient; these fields are what the
  checker compares the actual frames against. Fill them when the line depends
  on a specific action. Leave must_show_action empty when any footage of the
  place or mood would genuinely do, because a requirement that does not
  matter will reject usable clips.

- Do not reuse the same subject across beats. Repeated footage in one video
  reads as a mistake.
- Do not number the beats or add stage directions inside narration.
"""
    data, _cost = llm_backend.generate_json(prompt, _Script)
    script = _Script.model_validate(data)
    # Guard against the model over/under-shooting the beat count.
    script.beats = script.beats[:beats]
    for i, b in enumerate(script.beats, 1):
        log(f"   {i}. {b.narration[:70]}  [{', '.join(b.visual_queries())}]")
    return script


def _write_styled(topic: str, beats: int, style, content_mode: str,
                  log=print, meter=None, direction: str = "") -> _Script:
    """A story in a named style, with one retry when the shape comes back weak.

    One retry, not a loop. The failures worth re-asking for are the structural
    ones - an announced opening, every beat the same length - and a model that
    produces those twice will produce them a third time. Past that the script
    is rendered with its problems recorded, because a story that is merely
    flat is still a video and refusing to make one helps nobody.
    """
    import story_engine
    log(f"📝 Scripting '{topic}' — {style.label}, {beats} beats, "
        f"~{style.target_seconds:.0f}s")
    prompt = story_engine.build_prompt(topic, style, beats, content_mode,
                                       direction=direction)

    # Named rather than left to the provider's default, because a rate limiter
    # charges for what a request RESERVES: unspecified, a seven-beat script
    # was counted at 6,066 tokens against an 8,000-per-minute allowance and
    # could not run alongside anything else.
    #
    # The fixed part is REASONING headroom, and it is most of the number. The
    # configured model thinks before it answers: a measured seven-beat script
    # spent 3,206 tokens reasoning and 899 on the JSON itself. Sizing this
    # from the JSON alone truncated the answer into something that failed
    # validation, which looked exactly like a bad schema.
    ceiling = 3500 + 260 * max(1, beats)

    def _ask(text):
        """The primary text provider, preferring Gemini when configured or on quota fallback."""
        # When STORY_PRIMARY_PROVIDER is set to gemini (or by default if gemini is configured),
        # use Gemini 3.6 Flash for superior creative and structured storytelling.
        primary = os.environ.get("STORY_PRIMARY_PROVIDER", "").strip().lower()
        if primary == "gemini" and story_engine.gemini_available():
            try:
                log("   ✨ Generating script with Gemini 3.6 Flash...")
                return story_engine.write_with_gemini(text, _Script, log=log)
            except Exception as gemini_exc:
                log(f"   ⚠️ Gemini scriptwriting unavailable ({gemini_exc}); trying fallback text backend")

        if meter is not None:
            meter.check(len(text), ceiling)
        try:
            data, cost = llm_backend.generate_json(
                text, _Script, max_output_tokens=ceiling)
            if meter is not None:
                meter.spent(int(cost.get("input_tokens") or 0)
                            + int(cost.get("output_tokens") or 0),
                            model=cost.get("model"))
            return data
        except Exception as exc:
            if meter is not None and not story_engine.is_rate_limited(exc):
                meter.spent(None, model=None)
            if not story_engine.gemini_available():
                raise
            schema_failure = isinstance(exc, ValidationError)
            if not (schema_failure or story_engine.is_rate_limited(exc)):
                raise
            reason = ("the schema was not enforced" if schema_failure
                      else str(exc)[:120])
            log(f"   ⚠️ text provider refused: {reason}")
            return story_engine.write_with_gemini(text, _Script, log=log)

    script, notes = None, []
    for attempt in range(2):
        data = _ask(prompt)
        candidate = _Script.model_validate(data)
        candidate.beats = candidate.beats[:beats]
        notes = story_engine.repair_notes(candidate, style)
        script = candidate
        if not notes:
            break
        log(f"   ⚠️ {'; '.join(notes)}"
            + ("; asking once more" if attempt == 0 else "; keeping it"))
        if attempt == 0:
            prompt += ("\n\nYour previous attempt had these problems. Fix "
                       "them and keep everything that was working:\n"
                       + "\n".join(f"  - {note}" for note in notes))

    if not script.content_mode:
        script.content_mode = content_mode
    roles = story_style.plan_roles(style, len(script.beats))
    for index, (beat, role) in enumerate(zip(script.beats, roles), 1):
        log(f"   {index}. [{role}] {beat.narration[:64]}")
        log(f"      {beat.visual_scale or '-'}/{beat.visual_mode or '-'}  "
            f"[{', '.join(beat.visual_queries())}]")
    log(f"   headline: {script.headline or '(none)'}")
    if script.retention_line:
        log(f"   retention: {script.retention_line}")
    return script


# --------------------------------------------------------------------------- #
# 2. Voice (Piper)
# --------------------------------------------------------------------------- #

def _probe_duration(path: str) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", path],
        capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


_NARRATION_MESSAGES = {
    "budget_exhausted": ("Narration is temporarily unavailable because this "
                         "month's voice budget has been reached. Your credits "
                         "have not been charged."),
    "job_character_limit": ("This script is too long to narrate in one video. "
                            "Try fewer or shorter beats."),
    "character_limit": ("One of these lines is too long to narrate. Try "
                        "shortening it."),
    "voice_not_supported": ("That narrator is not available. Choose another "
                            "voice and try again."),
    "model_not_supported": ("The narration service is misconfigured. The "
                            "operator has been notified."),
    "not_configured": ("Narration is not available right now. Your credits "
                       "have not been charged."),
    "provider_cooldown": ("The narration service is busy. Please try again in "
                          "a few minutes."),
}


def _narration_message(code: str) -> str:
    """An actionable sentence, never a provider error string.

    Provider messages leak endpoints and occasionally keys, and none of them
    tell a creator what to do next.
    """
    return _NARRATION_MESSAGES.get(
        code, "Narration could not be produced. Your credits have not been "
              "charged. Please try again.")


class NarrationRefused(RuntimeError):
    """The chosen provider could not narrate and no substitute is permitted.

    Carries a `code` so the API can turn it into an actionable message and the
    worker can settle credits, rather than everything collapsing into one
    opaque failure.
    """

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _stage_workers(env_name: str, default: int) -> int:
    """How many concurrent provider calls a render stage may make.

    Reads `env_name` from the environment, clamped to 1..8. The default is the
    launch posture; 1 is the old sequential behaviour, kept so rolling the
    concurrency back is a one-line .env change rather than a code change.
    """
    try:
        value = int(os.environ.get(env_name, "").strip() or default)
    except ValueError:
        return default
    return max(1, min(value, 8))


def synth_voice(beats: list[_Beat], voice: str, out_dir: str, log=print,
                *, minimum_durations: list[float] | None = None,
                delivery: str = "standard", narration_context=None,
                narration_metadata: list | None = None,
                provider_voice: str | None = None,
                beat_plan: list | None = None):
    """One WAV per beat.

    `provider_voice` is the paid narrator chosen for THIS job, snapshotted when
    the job was created. `voice` remains the local Piper voice used for
    development and private testing.

    `beat_plan` carries the style's direction for each beat: how fast to speak
    it and how long to leave afterwards. Without it every beat gets the same
    speed and the same gap, which is the single most robotic property of a
    synthetic read - a narrator who pauses for exactly 0.35 seconds after
    every sentence, including the one before the reveal, is obviously a
    machine. With it, the silence after the pivot is twice the silence in the
    opening, because that is what the sentence deserves.

    When VOICE_PROVIDER pins Deepgram, a provider failure raises rather than
    falling back. A public beta that quietly substitutes a different narrator
    has shipped a video the creator did not ask for and said nothing.
    """
    import voice_config
    import narration_provider
    if delivery not in VOICE_DELIVERIES:
        raise ValueError("Unknown narration delivery")
    settings = VOICE_DELIVERIES[delivery]
    os.makedirs(out_dir, exist_ok=True)
    deepgram_audio = False
    details = []
    if narration_context is not None and narration_provider.configured():
        try:
            total_chars = sum(len(b.narration) for b in beats)
            if total_chars > narration_provider._integer("DEEPGRAM_MAX_CHARS_JOB", 8000, 16000):
                raise narration_provider.NarrationUnavailable("job_character_limit")
            def _speak(index: int):
                # The style's pace for this line, when there is one. A reveal
                # read at the same speed as the hook is a reveal nobody hears
                # arrive.
                pace = None
                if beat_plan is not None and index < len(beat_plan):
                    pace = getattr(beat_plan[index], "pace", None)
                return narration_provider.generate(
                    beats[index].narration,
                    os.path.join(out_dir, f"vo_{index:02d}.wav"),
                    narration_context, delivery=delivery,
                    voice=provider_voice, pace=pace)

            workers = _stage_workers("FACELESS_TTS_CONCURRENCY", 4)
            if workers > 1 and len(beats) > 1:
                # Beats are independent provider requests: one WAV and one
                # cache entry each, no shared state. Synthesising them
                # concurrently turns the stage from beats x latency into
                # roughly ceil(beats / workers) x latency, which on a
                # seven-beat short is most of the render's waiting time.
                # Any beat failing raises here exactly as the sequential loop
                # did, so the pinned-provider contract is unchanged.
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    details = list(pool.map(_speak, range(len(beats))))
            else:
                for i in range(len(beats)):
                    details.append(_speak(i))
            deepgram_audio = bool(beats)
        except Exception as exc:
            details = []
            if narration_provider.provider_required():
                # Pinned to this provider, so there is nothing to fall back to.
                # Raising here is what makes the setting mean something: the
                # alternative is a public job narrated by a different voice
                # from the one the creator selected, with no indication.
                code = getattr(exc, "args", ["provider_error"])
                code = str(code[0]) if code else "provider_error"
                raise NarrationRefused(
                    code,
                    _narration_message(code)) from None
            # Not pinned: a partial provider failure falls back for every beat
            # so the voice stays consistent across the video.
            log("Deepgram unavailable or budget reached; using the permitted local voice.")
    if not deepgram_audio:
        refusal = voice_config.voice_refusal(voice)
        if refusal:
            raise RuntimeError(f"Narration unavailable: {refusal}")
        model, config = voice_config.model_files(voice)

    use_cuda = os.environ.get("PIPER_CUDA", "").strip() == "1"
    wavs, durations = [], []
    for i, beat in enumerate(beats):
        wav = os.path.join(out_dir, f"vo_{i:02d}.wav")
        if not deepgram_audio:
            cmd = [voice_config.executable(), "-m", model, "--config", config, "-f", wav]
            if delivery != "standard":
                cmd += ["--length-scale", str(settings["length_scale"]),
                        "--sentence-silence", str(settings["sentence_silence"])]
            if use_cuda:
                cmd.append("--cuda")
            proc = subprocess.run(cmd, input=beat.narration, text=True,
                                  capture_output=True, timeout=180)
            if proc.returncode != 0 or not os.path.isfile(wav):
                raise RuntimeError(f"Local narration failed on beat {i}.")
            details.append({"provider": "piper", "model": voice_config.VOICES[voice]["id"], "cached": False})
        spoken_duration = _probe_duration(wav)
        if spoken_duration <= 0:
            raise RuntimeError("Piper failed: narration produced no audio")

        # Smart Pacing (Auto-Editor inspired): tighten synthetic dead silence inside speech
        try:
            import smart_pacing
            tight_wav = os.path.join(out_dir, f"vo_{i:02d}_tight.wav")
            pace_plan = smart_pacing.tighten_audio_file(
                wav, tight_wav,
                silence_threshold_db=-32.0,
                min_silence_duration=0.35,
                lead_in=0.10, tail_out=0.15,
                min_savings=0.20
            )
            if pace_plan.get("applied") and os.path.exists(tight_wav):
                os.replace(tight_wav, wav)
                spoken_duration = _probe_duration(wav)
                log(f"   ⚡ smart pacing: tightened beat {i+1} by {pace_plan['savings_seconds']:.2f}s")
        except Exception as pace_err:
            log(f"   ⚠️ smart pacing skipped on beat {i+1}: {pace_err}")

        # A hair of breathing room after each beat so cuts don't clip the tail.
        pad = os.path.join(out_dir, f"vo_{i:02d}_p.wav")
        minimum = minimum_durations[i] if minimum_durations is not None else 0
        # The style's pause for THIS beat, when there is one. A reveal is
        # followed by twice the silence of an opening; a beat mid-explanation
        # by less than either. The fixed gap remains the default so every
        # existing caller is unchanged.
        gap = settings["pause"]
        if beat_plan is not None and i < len(beat_plan):
            gap = max(0.0, float(getattr(beat_plan[i], "pause_after", gap)))
        padding = max(gap, minimum - spoken_duration)
        # This beat's place in the intensity curve, as an actual level.
        #
        # `narration_intensity` has existed on every role since the style was
        # written - 0.35 on the hook's setup, 0.92 on the reveal - and was
        # carried all the way through the timeline and then applied to nothing.
        # A measured export came back at a loudness range of 2.3 LU, which is
        # what "no energy" is when you measure it: every sentence at the same
        # level, including the one the whole video was built to arrive at.
        #
        # The narrator cannot be asked to lean in, so the mix leans in for it.
        gain = _intensity_gain(beat_plan[i] if beat_plan is not None
                               and i < len(beat_plan) else None)
        chain = f"apad=pad_dur={padding:.4f}"
        if gain:
            chain = f"volume={gain:.2f}dB,{chain}"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", wav,
             "-af", chain,
             "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", pad], check=True,
            timeout=120)
        wavs.append(pad)
        durations.append(_probe_duration(pad))
        log(f"   🎙️ beat {i+1}: {durations[-1]:.1f}s")

    # concat resolves `file` paths relative to the LIST file's dir, not cwd —
    # so basenames (all siblings in out_dir) are the portable form.
    concat_list = os.path.join(out_dir, "vo_concat.txt")
    with open(concat_list, "w") as fh:
        for w in wavs:
            fh.write(f"file '{os.path.basename(w)}'\n")
    vo = os.path.join(out_dir, "vo.wav")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", concat_list, "-c", "copy", vo], check=True)
    log(f"   🔊 voiceover total: {sum(durations):.1f}s")
    if narration_metadata is not None:
        narration_metadata.extend(details)
    return vo, durations


# --------------------------------------------------------------------------- #
# 3. B-roll (Pexels -> Pixabay -> Openverse/Wikimedia -> generated card)
# --------------------------------------------------------------------------- #


_CARD_COLORS = ["0x1e293b", "0x0f172a", "0x312e81", "0x134e4a", "0x3b0764",
                "0x7c2d12", "0x1e3a8a", "0x064e3b"]


def _intensity_gain(planned) -> float:
    """One beat's level, in dB, from its place in the intensity curve.

    Centred on the middle of the curve rather than on zero, so the video's
    overall loudness barely moves and only the RELATIONSHIP between beats
    changes - the mix still normalises to the same target afterwards.

    The range is deliberately small. Four and a half decibels is the
    difference between a read that has shape and one that drones; twelve would
    be the difference between a reveal and a quiet beat nobody can hear on a
    phone on a bus, which is where most of this is watched.
    """
    intensity = getattr(planned, "narration_intensity", None)
    if intensity is None:
        return 0.0
    return max(-3.0, min(2.5, (float(intensity) - 0.6) * 8.0))


def _gradient_card(query: str, dest: str, seconds: float, idx: int):
    """No stock key (or nothing matched): a drifting gradient with the query as a
    quiet caption. Keeps the render valid and still reads as a 'faceless' video."""
    c1 = _CARD_COLORS[idx % len(_CARD_COLORS)]
    c2 = _CARD_COLORS[(idx + 3) % len(_CARD_COLORS)]
    label = escape_filter_value(query.upper())
    dur = max(1, math.ceil(seconds))
    # gradients is a lavfi SOURCE (0 inputs); it must be the -i, not a -vf stage.
    src = (f"gradients=s={W}x{H}:c0={c1}:c1={c2}:x0=0:y0=0:x1={W}:y1={H}"
           f":d={dur}:r={FPS}:speed=0.008")
    vf = (f"drawtext=text='{label}':fontcolor=white@0.25:fontsize=58:"
          f"x=(w-text_w)/2:y=(h-text_h)/2")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", src,
         "-vf", vf, "-an", "-t", f"{dur}", dest], check=True)


# A narration beat is a unit of MEANING; a shot is a unit of ATTENTION, and
# they are not the same length. One clip held for a whole beat is five to eight
# seconds of a single slow zoom, which reads as slow however good the writing
# is. Cutting inside a beat is what creates pace.
#
# The floor matters more than the ceiling. Below about two seconds a viewer
# registers that something changed without taking in what it was, so the shot
# costs attention and returns nothing. Long beats get more shots; short ones
# stay whole rather than being chopped into flicker.
MIN_SHOT_SECONDS = 3.2
TARGET_SHOT_SECONDS = 4.5
MAX_SHOTS_PER_BEAT = 2


def shot_plan(seconds: float, target_seconds: float = TARGET_SHOT_SECONDS,
              max_shots: int = MAX_SHOTS_PER_BEAT,
              narration: str = "", transcript: dict | None = None,
              beat_start_time: float = 0.0) -> list:
    """Split one beat's duration into shot lengths.

    If `narration` is provided and has sentences, shot durations are aligned
    with the sentence boundaries so visual cuts match spoken sentence transitions.
    If `transcript` is provided, it uses the exact word timestamps from Whisper
    rather than guessing based on character count.
    """
    if seconds <= 0:
        return []
    effective_min_shot = MIN_SHOT_SECONDS
    if beat_start_time < 1.0:
        effective_min_shot = 1.8

    count = round(seconds / target_seconds)
    count = max(1, min(count, max_shots))
    while count > 1 and seconds / count < effective_min_shot:
        count -= 1
    if count == 1:
        return [round(seconds, 3)]

    # If narration is present, align shot durations to sentence boundaries
    if narration and count > 1:
        import re
        raw_sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', narration.strip()) if s.strip()]
        
        if transcript and transcript.get("segments"):
            # Attempt exact time alignment based on Whisper words
            sentence_durations = []
            words = []
            for seg in transcript["segments"]:
                for w in seg.get("words", []):
                    words.append(w)
            
            # Find the words belonging to this beat by filtering on beat_start_time and seconds
            beat_end_time = beat_start_time + seconds
            beat_words = [w for w in words if w["start"] >= beat_start_time - 0.5 and w["end"] <= beat_end_time + 0.5]
            
            if len(raw_sentences) == count and beat_words:
                # We have exactly `count` sentences, we can find the split points!
                # Simple heuristic: find the word that ends each sentence by matching punctuation.
                # Actually, Whisper word dicts often include punctuation.
                # Just divide the words proportionally by count? Or try to match strings.
                # A safer approach for now: if we have beat_words, we can proportionalize by word count
                # but using the EXACT times of those words.
                words_per_sent = [max(1, len(s.split())) for s in raw_sentences]
                
                word_idx = 0
                raw_durations = []
                last_time = beat_start_time
                for w_count in words_per_sent[:-1]:
                    word_idx += w_count
                    if word_idx - 1 < len(beat_words):
                        split_time = beat_words[word_idx - 1]["end"]
                        # Constrain the split time within the beat
                        split_time = max(beat_start_time, min(beat_end_time, split_time))
                        raw_durations.append(split_time - last_time)
                        last_time = split_time
                    else:
                        break
                
                raw_durations.append(beat_end_time - last_time)
                
                if all(d >= effective_min_shot for d in raw_durations) and len(raw_durations) == count:
                    rounded = [round(d, 3) for d in raw_durations[:-1]]
                    rounded.append(round(seconds - sum(rounded), 3))
                    return rounded

        # Fallback to character/word count proportion if exact timing fails or transcript missing
        if len(raw_sentences) == count:
            words_per_sent = [max(1, len(s.split())) for s in raw_sentences]
            total_words = sum(words_per_sent)
            raw_durations = [(w / total_words) * seconds for w in words_per_sent]
            if all(d >= effective_min_shot for d in raw_durations):
                rounded = [round(d, 3) for d in raw_durations[:-1]]
                rounded.append(round(seconds - sum(rounded), 3))
                return rounded
        elif len(raw_sentences) > count:
            words_per_sent = [max(1, len(s.split())) for s in raw_sentences]
            total_words = sum(words_per_sent)
            target_words = total_words / count
            buckets = [0] * count
            curr_b = 0
            for i, w in enumerate(words_per_sent):
                rem_sents = len(raw_sentences) - i
                rem_buckets = count - curr_b
                if curr_b < count - 1 and buckets[curr_b] > 0 and rem_sents <= rem_buckets:
                    curr_b += 1
                elif curr_b < count - 1 and buckets[curr_b] > 0 and (buckets[curr_b] + w * 0.5) >= target_words:
                    curr_b += 1
                buckets[curr_b] += w
            raw_durations = [(w / total_words) * seconds for w in buckets]
            if all(d >= effective_min_shot for d in raw_durations):
                rounded = [round(d, 3) for d in raw_durations[:-1]]
                rounded.append(round(seconds - sum(rounded), 3))
                return rounded

    # The last shot absorbs the rounding, so the total is exact and the
    # narration never runs past the picture.
    each = round(seconds / count, 3)
    plan = [each] * (count - 1)
    plan.append(round(seconds - each * (count - 1), 3))
    return plan


def _requirement(beat) -> "scene_vision.MustShow":
    """The full visual contract for one beat.

    Setting and exclusions are as load-bearing as the action: two real renders
    accepted an airport and a dental surgery at confidence 1.0 because nothing
    had said where the story lives.
    """
    forbidden = tuple(str(item).strip()
                      for item in (getattr(beat, "forbidden_substitutions", None) or [])
                      if str(item).strip())[:3]
    return scene_vision.MustShow(
        subject=getattr(beat, "must_show_subject", "") or "",
        action=getattr(beat, "must_show_action", "") or "",
        setting=getattr(beat, "must_show_setting", "") or "",
        forbidden=forbidden,
        # Empty unless a style filled it in, which keeps the question - and
        # therefore every cached verdict - identical for the classic path.
        mode=str(getattr(beat, "visual_mode", "") or "").strip().lower())


def _unresolved(found) -> bool:
    """Whether a search result still needs a human to look at it."""
    if not found:
        return True
    return bool(found[1].get("needsReview"))


def _mark_rewrite(provenance: dict, attempt) -> dict:
    """Record that this clip came from a rewritten search, and how.

    An illustration is a legitimate answer when the thing cannot be filmed,
    but it is not documentary footage of the thing, so it is labelled rather
    than passed off as a find.
    """
    marked = {**provenance, "rewritten": True,
              "rewriteStrategy": attempt.strategy}
    if attempt.note:
        marked["rewriteNote"] = attempt.note
    if attempt.is_illustration():
        marked["illustration"] = True
        note = marked.get("reviewReason") or ""
        marked["reviewReason"] = ((f"{note} | " if note else "")
                                  + "illustration standing in for footage "
                                    "that does not exist")
    return marked


def _better_of(first, second, attempt):
    """Keep the rewritten result only when it is actually better.

    Verified beats unverified, and that is the whole test. Otherwise the
    original stands: a second unverified clip is not an improvement on the
    first, and swapping for the sake of it would make the rewrite look like it
    accomplished something it did not.
    """
    if second is None:
        return first
    marked = (second[0], _mark_rewrite(second[1], attempt), second[2])
    if not _unresolved(marked):
        return marked
    return first if first is not None else marked


def _one_shot(beat, span, queries, used, out_dir, beat_index, shot_index,
              shot_total, log, context="", rewrites=None, budget=None,
              traces=None, must_shows=None, evidence_types=None, chosen_interp=None):
    """Find footage for one shot inside a beat.

    Returns {path, seconds, start, provenance}. Falls back to a gradient card
    for this shot alone rather than the whole beat, so one unmatched angle does
    not blank several seconds of video.

    A search that resolves nothing gets ONE rewritten attempt, spending what is
    left of this shot's candidate budget rather than a fresh one. Raising that
    budget from three to six was tried first and barely moved the unresolved
    rate: what remained were queries with no matching stock in existence, and
    no amount of looking finds footage that was never shot.

    `budget` is the JOB-level ceiling. The per-shot budget bounds one shot;
    nothing bounded their sum, so a five-beat job could legitimately make
    forty-eight vision calls with every individual limit respected. When it is
    spent, inspection stops and the remaining shots ship honestly unverified -
    the render still finishes, because failing a job outright over a ceiling
    throws away everything already paid for.

    `traces` collects one record per shot. Without it a flagged shot can only
    be examined by watching the video and guessing.
    """
    default_must_show = _requirement(beat)
    must_shows = must_shows or {}
    watch = render_trace.Stopwatch()
    trace = render_trace.ShotTrace(
        beat=beat_index + 1, shot=shot_index + 1, seconds=round(span, 2),
        initial_query=(list(queries) or [""])[0],
        narration_chars=len(str(getattr(beat, "narration", "") or "")))
    # Every inspection this shot performs, across the first search AND any
    # rewritten one. Counted out here rather than inside `fetch` because the
    # rewrite has to SHARE this shot's budget: the claim being tested is that a
    # better query beats more looking, which is only a test if the amount of
    # looking is held constant.
    spent = {"count": 0}
    # What the verifier already wrote down about the clips it turned away.
    # Evidence about what these queries RETURN - collected for free all along,
    # and until now thrown away.
    turned_down = []

    def _inspect(path, provenance):
        spent["count"] += 1
        trace.vision_attempts += 1
        if budget is not None and not budget.claim_vision_call():
            # The job ceiling, not this shot's. Reported with its own reason so
            # a summary can distinguish "this query was hard" from "the job ran
            # out of allowance before it got here".
            log(f"   job vision budget spent ({budget.stopped_by or 'ceiling'});"
                f" shipping the rest of this render unverified")
            return scene_vision.uninspected(
                scene_vision.BUDGET_EXHAUSTED,
                f"the job vision budget was spent "
                f"({budget.vision_calls} calls)")
        started = time.monotonic()
        q = provenance.get("query") or ""
        current_must_show = must_shows.get(q) or default_must_show
        verdict = scene_vision.verify(path, current_must_show, STOCK_CACHE,
                                      duration=span, log_fn=log, context=context)
        took = time.monotonic() - started
        # A verdict served from the content-addressed cache cost no call. Only
        # counting real calls is the difference between measuring spend and
        # measuring how often we asked.
        if verdict is not None and not verdict.cached:
            trace.gemini_calls += 1
            if budget is not None:
                budget.release_vision_call(cached=False, seconds=took)
        else:
            if budget is not None:
                budget.release_vision_call(cached=True, seconds=0.0)
        if verdict is not None and verdict.state == scene_vision.REJECTED:
            trace.rejections += 1
            trace.rejection_reasons.append(verdict.reason or "rejected")
            turned_down.append(query_rewrite.Rejection(
                query=str(provenance.get("query") or ""),
                reason=verdict.reason or "",
                detail=verdict.detail or ""))
        return verdict

    per_shot = scene_vision.max_candidates() if scene_vision.enabled() else 0
    # Hold a little back so a rewritten query has something to spend - but only
    # when a rewrite could actually happen, otherwise this is just a smaller
    # budget for nothing.
    reserve = (max(1, per_shot // 3)
               if per_shot > 1 and query_rewrite.enabled() else 0)
    trace.initial_candidates = per_shot - reserve

    q_primary = str((list(queries) or [''])[0])
    cur_must_show = must_shows.get(q_primary) if must_shows else default_must_show
    shot_diag = {}
    found = stock_media.fetch(queries, span, STOCK_CACHE, log=log,
                              exclude=used,
                              inspect=_inspect if per_shot else None,
                              inspect_budget=per_shot - reserve,
                              shot_index=shot_index,
                              evidence_types=evidence_types,
                              must_show=cur_must_show,
                              narration=getattr(beat, "narration", ""),
                              diagnostics_out=shot_diag)

    if reserve and _unresolved(found) and (budget is None or budget.can_rewrite()):
        attempt = query_rewrite.rewrite(
            must_shows.get(str((list(queries) or [''])[0])) or default_must_show, list(queries)[:3], turned_down,
            narration=getattr(beat, "narration", ""), log=log,
            memo=rewrites)
        if attempt:
            trace.rewrite_triggered = True
            trace.rewrite_query = list(attempt.queries)
            trace.rewrite_strategy = attempt.strategy
            if budget is not None:
                budget.note_rewrite()
            left = max(0, per_shot - spent["count"])
            trace.rewrite_candidates = left
            second = stock_media.fetch(
                attempt.queries, span, STOCK_CACHE, log=log, exclude=used,
                inspect=_inspect if left else None, inspect_budget=left,
                shot_index=shot_index, evidence_types=evidence_types,
                must_show=cur_must_show,
                narration=getattr(beat, "narration", ""),
                diagnostics_out=shot_diag)
            chosen = _better_of(found, second, attempt)
            # Each fetch claimed its clip; the one not kept goes back to the pool.
            kept = stock_media.clip_key(chosen[1]) if chosen is not None else None
            for result in (found, second):
                if result is not None and stock_media.clip_key(result[1]) != kept:
                    stock_media.release_clip(used, result[1])
            trace.rewrite_accepted = bool(
                chosen is not None and chosen is not found
                and (chosen[1] or {}).get("rewritten"))
            found = chosen

    label = f"beat {beat_index + 1}"
    if shot_total > 1:
        label += f" shot {shot_index + 1}/{shot_total}"

    def _finish(entry, credit):
        # The contract this shot was held to, persisted with it. A later
        # replacement has to be judged against the SAME requirement, and
        # rebuilding it from the request instead would let a replacement move
        # the target until something passed.
        q = credit.get("query") or ""
        current_must_show = must_shows.get(q) or default_must_show
        credit.setdefault("mustShow", {
            "subject": current_must_show.subject, "action": current_must_show.action,
            "setting": current_must_show.setting,
            "relationship": current_must_show.relationship,
            "forbidden": list(current_must_show.forbidden)})
        credit.setdefault("plannerVersion", str(os.environ.get("NARRATIVE_PLANNER_VERSION", "legacy")))
        if chosen_interp is not None:
            credit.setdefault("visualIntent", {
                "evidenceType": str(getattr(chosen_interp, "evidence_type", "DIRECT")),
                "visualFeasibility": str(getattr(chosen_interp, "visual_feasibility", "")),
                "preferredSource": str(getattr(chosen_interp, "preferred_source", "")),
            })
        trace.elapsed_ms = watch.ms()
        trace.accepted_query = str(credit.get("query") or "")
        trace.accepted_candidate = (
            f"{credit.get('provider')}:{credit.get('asset_id')}")
        trace.verification_status = str(
            credit.get("verificationStatus")
            or ("verified" if not credit.get("needsReview")
                else "unverified_not_inspected"))
        if trace.verification_status != "verified":
            trace.fallback_reason = str(credit.get("fallback_reason")
                                        or credit.get("verificationReason")
                                        or credit.get("reviewReason") or "")[:160]
        r_diag = credit.get("retrievalDiagnostics") or {}
        trace.queries_ensemble = r_diag.get("queries") or list(queries)
        trace.unique_candidates = r_diag.get("unique_candidates", 0)
        trace.candidate_pool_shortage = r_diag.get("candidate_pool_shortage", False)
        trace.failure_category = r_diag.get("failure_category") or ""
        if trace.verification_status != "verified" and trace.failure_category and not trace.fallback_reason:
            trace.fallback_reason = trace.failure_category.lower()
        # One JSON line per shot. The log is the thing that survives, so the
        # record goes there rather than into a structure that dies with the
        # process.
        log(trace.line())
        if traces is not None:
            traces.append(trace)
        return entry

    safe_fallback = (os.environ.get("RENDER_VISUAL_INTELLIGENCE", "false").strip().lower() in {"1", "true", "yes", "on"} or scene_vision.enabled())
    if found:
        path, credit, source = found
        vision = credit.get("vision") or {}
        is_ver = (credit.get("verificationStatus") == "verified" or credit.get("candidateState") == stock_media.STATE_VISION_VERIFIED)
        if is_ver or not safe_fallback:
            credit = {**credit, "beat": beat_index + 1, "shot": shot_index + 1,
                      # Where the action was seen, else where the picture
                      # stops being black (stock_media.visible_start), else 0.
                      "sourceStart": float(vision.get("start") or credit.get("sourceStart") or 0.0),
                      "verified": is_ver,
                      "fallback": not is_ver,
                      "fallback_reason": None if is_ver else (credit.get("fallback_reason") or "no_verified_candidate")}
            if not is_ver and "candidateState" not in credit:
                credit["candidateState"] = stock_media.STATE_FALLBACK_UNVERIFIED
                credit["verificationStatus"] = "fallback_unverified"
                credit["needsReview"] = True
            if credit.get("asset_id"):
                used.add(f"{credit.get('provider')}:{credit.get('asset_id')}")
            source_label = "cached" if source == "cache" else credit["provider"]
            log(f"   🎞️ {label}: {source_label} '{credit['query']}' ({span:.1f}s)")
            trace.final_source = "STOCK"
            trace.stock_verified = is_ver
            return _finish({"path": path, "seconds": span,
                            "start": credit["sourceStart"], "provenance": credit},
                           credit)
        else:
            stock_media.release_clip(used, credit)
            log(f"   🛡️ {label}: unverified candidate rejected under safe fallback; routing to visual fallback engine")

    if visual_fallback.is_visual_fallback_enabled():
        if chosen_interp is None:
            q_primary = str((list(queries) or [''])[0])
            c_must_show = must_shows.get(q_primary) if must_shows else default_must_show
            c_evidence = evidence_types.get(q_primary, "DIRECT") if evidence_types else "DIRECT"
            chosen_interp = visual_intelligence.VisualInterpretation(
                query=q_primary,
                must_show=c_must_show,
                evidence_type=c_evidence,
                concept=q_primary,
                rationale="direct query",
                _custom_queries=list(queries)
            )
        import perf_timer
        perf_timer.start("AI image")
        res = visual_fallback.resolve_visual_for_shot(
            span=span,
            beat=beat,
            shot_index=shot_index,
            beat_index=beat_index,
            chosen_interp=chosen_interp,
            used=used,
            cache_dir=STOCK_CACHE,
            out_dir=out_dir,
            log=log,
            context=context,
            budget=budget,
            stock_result=found,
            stock_diag=shot_diag,
            trace=trace
        )
        perf_timer.end("AI image")
        prov = res.provenance
        prov.update({
            "beat": beat_index + 1,
            "shot": shot_index + 1,
            "verified": (res.status == "VERIFIED"),
            "fallback": (res.status != "VERIFIED"),
            "source_type": res.source_type,
        })

        # Phase 5.5 Safety Invariant: Renderer rejects any unverified AI or unbounded provenance state
        prov_state = prov.get("provenance_state") or prov.get("verification_state")
        if (prov_state not in visual_fallback.RENDERABLE_PROVENANCE_STATES
                and prov_state not in visual_fallback.PLACEHOLDER_PROVENANCE_STATES):
            log(f"   🛡️ {label}: provenance state '{prov_state}' not in RENDERABLE_PROVENANCE_STATES; enforcing procedural card")
            card = os.path.join(out_dir, f"card_{beat_index:02d}_{shot_index}.mp4")
            _gradient_card(getattr(beat, "visual_query", "") or "cosmic scene", card, span, beat_index)
            prov = visual_fallback.procedural_fallback_provenance(
                beat=beat_index + 1,
                shot=shot_index + 1,
                query=getattr(beat, "visual_query", "") or "",
                reason="unverified_safety_guardrail",
                review_reason="no verified visual provenance was available",
            )
            return _finish({"path": card, "seconds": span, "start": 0.0, "provenance": prov}, prov)

        return _finish({"path": res.path, "seconds": span, "start": 0.0, "provenance": prov}, prov)

    # TEMPORARY BETA (VISUAL_AI_UNVERIFIED_RESCUE): stock found nothing usable,
    # so try one Cloudflare image before the gradient card. It ships
    # AI_UNVERIFIED + needsReview and never passes through the vision verifier.
    rescued = visual_fallback.rescue_shot_unverified(
        span=span, beat=beat, beat_index=beat_index, shot_index=shot_index,
        must_show=cur_must_show or default_must_show, query=q_primary,
        failure_category=shot_diag.get("failure_category"), used=used,
        out_dir=out_dir, log=log, budget=budget, trace=trace)
    if rescued is not None:
        credit = {**rescued["provenance"],
                  "retrievalDiagnostics": dict(shot_diag),
                  "failure_category": shot_diag.get("failure_category")}
        return _finish({"path": rescued["path"], "seconds": span, "start": 0.0,
                        "provenance": credit}, credit)

    card = os.path.join(out_dir, f"card_{beat_index:02d}_{shot_index}.mp4")
    _gradient_card(beat.visual_query, card, span, beat_index)
    log(f"   🎨 {label}: gradient card (no verified footage matched)")
    fail_cat = shot_diag.get("failure_category") or "no_verified_candidate"
    credit = {"beat": beat_index + 1, "shot": shot_index + 1,
              "provider": "rshorts-generated", "source_url": "",
              "asset_id": f"gradient-{beat_index + 1}-{shot_index + 1}",
              "author": "rshorts",
              "license": "First-party generated visual",
              "attribution_url": "", "media_type": "generated",
              "match": "none", "sourceStart": 0.0,
              "verified": False,
              "fallback": True,
              "fallback_reason": fail_cat.lower(),
              "candidateState": stock_media.STATE_FALLBACK_UNVERIFIED,
              "needsReview": True,
              "verificationStatus": "fallback_unverified",
              "reviewReason": "no verified footage matched this line",
              "query": beat.visual_query,
              "retrieval_date": time.strftime("%Y-%m-%d"),
              "retrievalDiagnostics": dict(shot_diag),
              "failure_category": shot_diag.get("failure_category")}
    return _finish({"path": card, "seconds": span, "start": 0.0,
                    "provenance": credit}, credit)


def fetch_broll(beats: list[_Beat], durations: list[float], out_dir: str, log=print,
                *, return_provenance: bool = False, shots: bool = False,
                context: str = "", budget=None, on_progress=None,
                planner_config: "narrative_planner_adapter.PlannerConfig | None" = None):
    """Footage for every beat, under one job-wide ceiling.

    `budget` is a `job_budget.JobBudget`. Passing None keeps the old
    behaviour - unbounded - which is what every non-production caller wants;
    the worker supplies one. Every per-shot limit until now composed into no
    limit at all: eight shots at six candidates is forty-eight vision calls
    with every individual bound respected.
    """
    os.makedirs(STOCK_CACHE, exist_ok=True)
    paths, provenance = [], []
    # The same clip appearing in two beats of one short reads as a bug to a
    # viewer, and the broadening ladder makes it likely: the generic safety-net
    # query is the same shape for every beat, so it returns the same asset.
    used: set[str] = set()
    # One rewrite per REQUIREMENT, not per shot. Every shot inside a beat
    # shares that beat's contract, so without this a three-shot beat buys
    # three model calls and gets three near-identical answers.
    rewrites: dict = {}
    traces: list = []
    shot_list = []
    # How many shots this render owes, counted before any are fetched, so
    # progress is a fraction of the real work and not of elapsed time. A bar
    # driven by a clock keeps moving after the thing has hung.
    total_shots = (sum(len(shot_plan(dur)) for dur in durations) if shots
                   else len(beats))
    say_progress = on_progress or (lambda done, total: None)
    pending = []
    
    visual_plans = []
    if narrative_planner_adapter is None or visual_planner_provider is None:
        planner_config = None  # optional planning stack absent: legacy queries
    else:
        planner_config = planner_config or narrative_planner_adapter.config_from_params()
    import perf_timer
    perf_timer.start("planning")
    if planner_config is not None and (planner_config.enabled or visual_intelligence.enabled()):
        beat_narrations = [getattr(b, "narration", "") for b in beats]
        log("   🧠 Generating Visual Scene Plan...")
        try:
            provider = visual_planner_provider.get_provider(planner_config.provider)
            visual_plans = provider.plan(
                context,
                beat_narrations,
            )
            valid, visual_plans, planner_errors = narrative_planner_adapter.validate_interpretations(
                visual_plans, beat_count=len(beats))
            if not valid:
                log("   ⚠️ Visual planner contract rejected; using legacy queries: " + "; ".join(planner_errors[:3]))
                visual_plans = []
            elif planner_config.mode == "shadow":
                shadow_proposals = narrative_planner_adapter.plan_shadow_beats(
                    context, beats, durations, config=planner_config
                )
                metrics = narrative_planner_adapter.shadow_metrics(
                    visual_plans, len(beats), planner_config.version,
                    provider=provider.provider_id)
                metrics["shadowProposals"] = [
                    p.to_dict() if hasattr(p, "to_dict") else p for p in shadow_proposals
                ]
                log(json.dumps({"narrativePlanner": metrics}, sort_keys=True))
                visual_plans = []
            elif planner_config.mode == "active":
                log(json.dumps({
                    "narrativePlanner": {
                        "mode": "active",
                        "version": planner_config.version,
                        "contractSha256": narrative_planner_adapter.contract_hash(visual_plans),
                    }
                }, sort_keys=True))
        except visual_planner_provider.PlannerError as exc:
            log(f"   ⚠️ Visual planner provider error; using legacy queries: {exc}")
            visual_plans = []
        except Exception as exc:
            log(f"   ⚠️ Visual planner unavailable; using legacy queries ({type(exc).__name__})")
            visual_plans = []
            
    perf_timer.end("planning")
    perf_timer.start("visual acquisition")

    beat_start_time = 0.0
    for i, (beat, dur) in enumerate(zip(beats, durations)):
        if shots:
            # Each shot is shorter than the beat, which also widens the pool:
            # acceptable() rejects a clip shorter than what it must cover, so
            # asking for 3s instead of 8s qualifies far more footage.
            if getattr(beat, "visual_shots", None) and len(beat.visual_shots) > 1:
                target_sec = 2.8
                max_s = min(5, max(len(beat.visual_shots), 3))
                plan = shot_plan(dur, target_seconds=target_sec, max_shots=max_s, narration=getattr(beat, "narration", ""), transcript=transcript, beat_start_time=beat_start_time)
                for shot_index, span in enumerate(plan):
                    if visual_plans and i < len(visual_plans) and visual_plans[i]:
                        interps = visual_plans[i]
                        priority = {"DIRECT": 1, "CONTEXTUAL": 2, "CONCEPTUAL": 3, "METAPHORICAL": 4}
                        sorted_interps = sorted(interps, key=lambda x: priority.get(str(getattr(x, "evidence_type", "DIRECT")).upper(), 5))
                        chosen_interp = sorted_interps[shot_index % len(sorted_interps)]
                        ensemble = chosen_interp.queries
                        must_shows_map = {q: chosen_interp.must_show for q in ensemble}
                        evidence_types_map = {q: chosen_interp.evidence_type for q in ensemble}
                    else:
                        ensemble = beat.visual_queries(shot_index=shot_index)
                        must_shows_map = None
                        evidence_types_map = None
                        chosen_interp = None
                    pending.append((i, beat, span, ensemble, shot_index, len(plan), must_shows_map, evidence_types_map, chosen_interp))
            else:
                plan = shot_plan(dur, narration=getattr(beat, "narration", ""), transcript=transcript, beat_start_time=beat_start_time)
                queries = beat.visual_queries()
                for shot_index, span in enumerate(plan):
                    if visual_plans and i < len(visual_plans) and visual_plans[i]:
                        interps = visual_plans[i]
                        priority = {"DIRECT": 1, "CONTEXTUAL": 2, "CONCEPTUAL": 3, "METAPHORICAL": 4}
                        sorted_interps = sorted(interps, key=lambda x: priority.get(str(getattr(x, "evidence_type", "DIRECT")).upper(), 5))
                        chosen_interp = sorted_interps[shot_index % len(sorted_interps)]
                        ensemble = chosen_interp.queries
                        must_shows_map = {q: chosen_interp.must_show for q in ensemble}
                        evidence_types_map = {q: chosen_interp.evidence_type for q in ensemble}
                    else:
                        ensemble = queries[shot_index:] + queries[:shot_index]
                        must_shows_map = None
                        evidence_types_map = None
                        chosen_interp = None
                    pending.append((i, beat, span, ensemble, shot_index, len(plan), must_shows_map, evidence_types_map, chosen_interp))
            beat_start_time += dur
            continue
        default_must_show = _requirement(beat)
        must_shows_map = None

        def _inspect(path, provenance, _need=default_must_show, _dur=dur, _job=budget):
            # The job ceiling applies to this path too. It used to call the
            # checker directly, bounded only per beat, so a render here could
            # dispatch past JOB_MAX_VISION_CALLS.
            if _job is not None and not _job.claim_vision_call():
                return scene_vision.uninspected(
                    scene_vision.BUDGET_EXHAUSTED,
                    f"the job vision budget was spent ({_job.vision_calls} calls)")
            started = time.monotonic()
            import perf_timer
            perf_timer.start("verification")
            verdict = scene_vision.verify(path, _need, STOCK_CACHE,
                                          duration=_dur, log_fn=log,
                                          context=context)
            perf_timer.end("verification")
            if _job is not None:
                cached = bool(verdict is not None and verdict.cached)
                _job.release_vision_call(
                    cached=cached, seconds=0.0 if cached else time.monotonic() - started)
            return verdict

        # Per-beat candidate cap. Named apart from `budget`, the job-level
        # JobBudget, which this assignment used to overwrite with an integer.
        per_beat = scene_vision.max_candidates() if scene_vision.enabled() else 0
        found = stock_media.fetch(
            beat.visual_queries(), dur, STOCK_CACHE, log=log, exclude=used,
            inspect=_inspect if per_beat else None, inspect_budget=per_beat,
            shot_index=i, must_show=default_must_show)
        if found:
            path, credit, source = found
            is_ver = (credit.get("verificationStatus") == "verified" or credit.get("candidateState") == stock_media.STATE_VISION_VERIFIED)
            credit = {**credit, "beat": i + 1,
                      "verified": is_ver,
                      "fallback": not is_ver,
                      "fallback_reason": None if is_ver else (credit.get("fallback_reason") or "no_verified_candidate")}
            if not is_ver and "candidateState" not in credit:
                credit["candidateState"] = stock_media.STATE_FALLBACK_UNVERIFIED
                credit["verificationStatus"] = "fallback_unverified"
                credit["needsReview"] = True
            # Where in the source the required action actually happens. The
            # default of 0 is what the pipeline did before and is wrong for a
            # lot of real footage: archival film opens on a title card and
            # stock usually opens on an establishing beat.
            vision = credit.get("vision") or {}
            credit["sourceStart"] = float(vision.get("start") or 0.0)
            marker = f"{credit.get('provider')}:{credit.get('asset_id')}"
            if credit.get("asset_id"):
                used.add(marker)
            paths.append(path)
            provenance.append(credit)
            label = "cached" if source == "cache" else credit["provider"]
            log(f"   🎞️ beat {i+1}: {label} '{credit['query']}'")
            say_progress(len(paths), total_shots)
            continue

        card = os.path.join(out_dir, f"card_{i:02d}.mp4")
        _gradient_card(beat.visual_query, card, dur, i)
        paths.append(card)
        provenance.append({
            "beat": i + 1, "provider": "rshorts-generated",
            "source_url": "", "asset_id": f"gradient-{i + 1}",
            "author": "rshorts", "license": "First-party generated visual",
            "match": "none", "sourceStart": 0.0,
            "verified": False,
            "fallback": True,
            "fallback_reason": "no_verified_candidate",
            "candidateState": stock_media.STATE_FALLBACK_UNVERIFIED,
            "needsReview": True,
            "verificationStatus": "fallback_unverified",
            "reviewReason": "no verified footage matched this line",
            "attribution_url": "",
            "retrieval_date": time.strftime("%Y-%m-%d"),
            "media_type": "generated", "query": beat.visual_query,
        })
        log(f"   🎨 beat {i+1}: gradient card (all media searches failed)")
        say_progress(len(paths), total_shots)
    if pending:
        # Shots are independent provider round-trips (search, download,
        # vision), so they run concurrently: the stage stops being
        # shots x latency. The shared `used` set is claimed atomically when a
        # clip is selected (stock_media.claim_clip), so two concurrent shots
        # can no longer both pick the same top-ranked clip; the loser takes its
        # next candidate. The dedup post-pass below stays as a safety net.
        def _work(index: int):
            beat_i, beat, span, ordered, shot_index, shot_n, must_shows_map, evidence_types_map, chosen_interp = pending[index]
            entry = _one_shot(beat, span, ordered, used, out_dir,
                              beat_i, shot_index, shot_n, log, context,
                              rewrites=rewrites, budget=budget, traces=traces,
                              must_shows=must_shows_map, evidence_types=evidence_types_map,
                              chosen_interp=chosen_interp)
            return index, entry

        workers = min(_stage_workers("FACELESS_FETCH_CONCURRENCY", 3),
                      max(1, len(pending)))
        entries: list = [None] * len(pending)
        finished = {"count": 0}
        if workers > 1 and len(pending) > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(_work, index)
                           for index in range(len(pending))]
                for future in as_completed(futures):
                    index, entry = future.result()
                    entries[index] = entry
                    finished["count"] += 1
                    say_progress(finished["count"], total_shots)
        else:
            for index in range(len(pending)):
                _, entry = _work(index)
                entries[index] = entry
                finished["count"] += 1
                say_progress(finished["count"], total_shots)
        shot_list.extend(entries)
        # Post-pass visual deduplication:
        # If any asset ID repeats across shots in the video, replace the duplicate with a safe gradient card
        seen_assets = {}
        for s_idx, shot_entry in enumerate(shot_list):
            prov = (shot_entry or {}).get("provenance") or {}
            asset_id = prov.get("asset_id")
            provider = prov.get("provider")
            if not asset_id or provider == "rshorts-generated":
                continue
            key = f"{provider}:{asset_id}"
            if key in seen_assets:
                prev_idx = seen_assets[key]
                log(f"   ⚠️ Visual repetition detected: shot {s_idx+1} duplicates shot {prev_idx+1} ({key}). Replacing with safe fallback.")
                card_path = os.path.join(out_dir, f"card_dedup_{s_idx:02d}.mp4")
                _gradient_card(prov.get("query", "transition"), card_path, shot_entry["seconds"], s_idx)
                shot_entry["path"] = card_path
                shot_entry["provenance"]["fallback"] = True
                shot_entry["provenance"]["fallback_reason"] = f"visual_repetition_of_shot_{prev_idx+1}"
                shot_entry["provenance"]["candidateState"] = stock_media.STATE_FALLBACK_UNVERIFIED
                shot_entry["provenance"]["verificationStatus"] = "fallback_unverified"
                shot_entry["provenance"]["needsReview"] = True
                shot_entry["provenance"]["provider"] = "rshorts-generated"
                shot_entry["provenance"]["asset_id"] = f"gradient-dedup-{s_idx+1}"
            else:
                seen_assets[key] = s_idx
    if shots:
        # One summary line per job. Twenty cold-topic renders can then be
        # answered by grepping twenty logs instead of watching twenty videos.
        summary = render_trace.summarise(traces, budget)
        log(summary.line())
        log(f"   📊 {summary.verified}/{summary.shots} verified, "
            f"{summary.budget_exhausted} on a spent budget, "
            f"{summary.rewrites_accepted}/{summary.rewrites_triggered} rewrites "
            f"accepted, {summary.gemini_calls} vision calls"
            + (f", stopped by {summary.stopped_by}" if summary.stopped_by else ""))
        return shot_list
    return (paths, provenance) if return_provenance else paths


# --------------------------------------------------------------------------- #
# 4. Assemble
# --------------------------------------------------------------------------- #

def _segment(src: str, seconds: float, out: str, push_in: bool,
             start: float = 0.0):
    """Fill src to 1080x1920 for `seconds`, looping if short, with a slow Ken
    Burns move (alternating push in / pull out).

    `start` is where to read from in the source. It defaults to the beginning,
    which is what this did before and is the wrong choice for a lot of real
    footage - archival film opens on a title card, and stock clips usually
    open on an establishing beat before anything happens. When the scene has
    been inspected, this is the point the action was actually seen to start.
    """
    # Clamp the offset so the clip cannot run out mid-segment.
    #
    # This runs with -stream_loop -1, and acceptable() only guarantees a source
    # at least as long as the BEAT. Seeking eats that margin, so a clip just
    # long enough wraps back to frame one partway through and the viewer sees a
    # hard jump. Reported as "shaking" on the first sample, and it could only
    # happen on offset beats, which is why the pre-verification render looked
    # smoother.
    #
    # Losing some of the action is better than a visible cut, so the offset
    # yields rather than the duration.
    #
    # None of it applies to a still: there is no interval to seek into and no
    # margin to eat, so the probe is skipped along with the seek.
    still = os.path.splitext(src)[1].lower() in _STILL_SUFFIXES
    if start > 0 and not still:
        available = _probe_duration(src)
        if available > 0:
            latest = available - seconds
            if latest < start:
                start = max(0.0, latest)
    frames = max(1, round(seconds * FPS))
    # Energetic, human-like camera motion: smooth zoom-in on hook/emphasis, controlled pull-out
    zoom_speed = 0.0012 if seconds <= 2.5 else 0.0008
    z_expr = (f"min(1+{zoom_speed}*on,1.15)" if push_in
              else f"if(lte(on,1),1.15,max(1.15-{zoom_speed}*on,1))")
    # Resample by TIMESTAMP to the output rate first. zoompan emits one frame
    # per input frame, so without this a 24 fps clip played 1.25x too fast and
    # a 60 fps clip at half speed - the "frame rate issue" viewers saw in the
    # middle of videos, wherever a non-30 fps stock clip landed.
    vf = (
        f"fps={FPS},"
        f"scale={math.ceil(W*1.25)}:{math.ceil(H*1.25)}:"
        f"force_original_aspect_ratio=increase,"
        f"crop={math.ceil(W*1.25)}:{math.ceil(H*1.25)},"
        f"zoompan=z='{z_expr}':d=1:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":s={W}x{H}:fps={FPS},"
        f"trim=end_frame={frames},setpts=PTS-STARTPTS,setsar=1,format=yuv420p"
    )
    # A still is looped by the image demuxer, never by -stream_loop.
    #
    # -stream_loop -1 on a single image HANGS: `trim` stops emitting once it
    # has the frames it needs, so no output timestamp ever advances past -t,
    # while the input side loops forever with nothing to stop it. ffmpeg spins
    # until the timeout kills it and the whole render fails. Seeking into a
    # still is meaningless too, so both are dropped together.
    if still:
        head = ["-loop", "1"]
    else:
        head = ["-stream_loop", "-1"]
        # Input seeking, before -i, so ffmpeg jumps rather than decoding and
        # discarding everything up to the offset. On a ten-minute source read
        # for eight seconds that is the difference between instant and slow.
        if start > 0:
            head += ["-ss", f"{start:.3f}"]
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", *head,
         "-i", src, "-t", f"{seconds + 0.2:.3f}",
         "-vf", vf, "-an", "-r", str(FPS),
         *video_encode_args(QUALITY_FAST), out],
        check=True, timeout=max(120, seconds * 40))


def estimated_transcript(beats, durations: list[float]) -> dict:
    """Word timings from known narration slots, avoiding a second STT pass."""
    words, offset = [], 0.0
    for beat, duration in zip(beats, durations):
        tokens = str(beat.narration or "").split()
        usable = max(0.1, duration - 0.12)
        step = usable / max(1, len(tokens))
        for index, token in enumerate(tokens):
            words.append({
                "word": (" " if words else "") + token,
                "start": offset + index * step,
                "end": offset + min(usable, (index + 1) * step),
            })
        offset += duration
    return {"text": " ".join(str(b.narration) for b in beats),
            "segments": [{"words": words}]}


def _music_bed(out_dir: str, total: float) -> str | None:
    tracks = sorted(glob.glob(os.path.join(MUSIC_DIR, "*.mp3")) +
                    glob.glob(os.path.join(MUSIC_DIR, "*.m4a")) +
                    glob.glob(os.path.join(MUSIC_DIR, "*.wav")))
    if not tracks:
        return None
    bed = os.path.join(out_dir, "bed.wav")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1",
         "-i", tracks[0], "-t", f"{total:.3f}",
         "-af", "volume=0.12,afade=t=out:st=%.2f:d=1.5" % max(0, total - 1.5),
         bed], check=True)
    return bed


def _story_audio(vo_wav, out_dir, timeline, style, log):
    """Narration, bed and effects mixed against the story's own clock.

    Returns (path, report). Falls back to the bare narration on any failure -
    everything here is a layer on top of a video that already works, and none
    of it is worth losing a render for.
    """
    import audio_mix
    import music_catalog
    import sfx

    track = music_catalog.bed_for(timeline, style,
                                  os.path.join(out_dir, "bed.wav"), log=log)
    cues = sfx.build(timeline.sfx_events(), os.path.join(out_dir, "sfx"),
                     log=log) if getattr(style, "sfx_enabled", False) else []
    mixed = os.path.join(out_dir, "mix.wav")
    report = audio_mix.build(
        vo_wav, mixed, music=track, sfx_events=cues,
        music_curve=timeline.curve("music_intensity"),
        bed_db=float(getattr(style, "music_bed_db", -22.0)),
        duck_db=float(getattr(style, "music_duck_db", -8.0)),
        total=timeline.total, log=log)
    report["track"] = music_catalog.credit(track)
    path = report.get("path") or vo_wav
    return (path if os.path.isfile(path) else vo_wav), report


def _finish_assembly(script, segs, vo_wav, out_dir, log, music, durations,
                     timeline=None, style=None, transcript=None):
    """Concatenate the shots, lay the voiceover over them and burn
    captions. Shared by the per-beat and per-shot paths, which differ
    only in how the segment list was built.

    With a `timeline` the audio is mixed against the story's clock - bed
    shaped by the music curve, effects at the beats that earned them - and the
    headline is drawn into a band above the picture. Without one this is
    exactly the render it has always been.
    """
    concat_list = os.path.join(out_dir, "seg_concat.txt")
    with open(concat_list, "w") as fh:
        for s in segs:
            fh.write(f"file '{os.path.basename(s)}'\n")
    silent = os.path.join(out_dir, "silent.mp4")
    import perf_timer
    perf_timer.start("FFmpeg")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", concat_list, "-c", "copy", silent], check=True)
    perf_timer.end("FFmpeg")

    total = _probe_duration(silent)

    # The headline goes on before the audio, while the track is video-only:
    # the band is a scale-and-pad, so doing it here costs one encode instead
    # of re-encoding a muxed file. Captions are burned last, on top.
    if style is not None:
        import perf_timer
        perf_timer.start("HyperFrames")
        silent = story_overlay.apply(
            silent, os.path.join(out_dir, "framed.mp4"), style=style,
            headline=getattr(script, "headline", "") or "",
            retention=getattr(script, "retention_line", "") or "", log=log)
        perf_timer.end("HyperFrames")

    # The story path mixes its own audio: one track, already carrying the bed
    # and the effects at the times the timeline says, already normalised.
    # Muxing it is then a copy rather than a second filter graph deciding
    # levels for a second time.
    audio_report = None
    if timeline is not None and style is not None:
        vo_wav, audio_report = _story_audio(vo_wav, out_dir, timeline, style, log)
        bed = None
    else:
        bed = _music_bed(out_dir, total) if music else None

    voiced = os.path.join(out_dir, "voiced.mp4")
    import perf_timer
    perf_timer.start("FFmpeg")
    if bed:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", silent, "-i", vo_wav,
             "-i", bed, "-filter_complex",
             "[1:a]apad[vo];[2:a][vo]sidechaincompress=threshold=0.03:ratio=6:"
             "attack=20:release=300[duck];[vo][duck]amix=inputs=2:duration=first[a]",
             "-map", "0:v", "-map", "[a]", "-shortest",
             *faceless_audio_args(), "-c:v", "copy", voiced], check=True)
    else:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", silent, "-i", vo_wav,
             "-map", "0:v", "-map", "1:a", "-shortest",
             *faceless_audio_args(), "-c:v", "copy", voiced], check=True)
    perf_timer.end("FFmpeg")

    # If the transcript was provided by the caller (who generated it earlier for
    # visual planning), use it. Otherwise, generate it now or fallback.
    if transcript is None:
        log("   💬 timing captions (whisper ASR alignment)...")
        try:
            import transcribe_backends
            asr_res = transcribe_backends.transcribe_media(vo_wav)
            if asr_res and asr_res.get("segments") and any(s.get("words") for s in asr_res["segments"]):
                transcript = asr_res
                log("   ✅ whisper aligned exact word timestamps for voiceover")
        except Exception as asr_err:
            log(f"   ⚠️ Whisper alignment fallback ({asr_err})")

    if transcript is None:
        transcript = estimated_transcript(script.beats, durations)
    # Renamed from `style`, which now means the STORY style and was silently
    # shadowed here. Two different things called the same name inside one
    # function is a bug waiting for whoever edits it next.
    caption_style = story_captions.plan(FACELESS_CAPTION_STYLE, script,
                                        timeline, style)
    ass = os.path.join(out_dir, "captions.ass")
    final = os.path.join(out_dir, f"{_slug(script.title)}.mp4")
    made = _subs.generate_ass(
        transcript, 0.0, total + 1, ass,
        max_chars=caption_style["max_chars"],
        max_duration=caption_style["max_duration"],
        alignment=caption_style["alignment"],
        fontsize=caption_style["font_size"],
        font_name=caption_style["font_name"],
        font_color=caption_style["font_color"],
        border_color=caption_style["border_color"],
        border_width=caption_style["border_width"],
        highlight_color=caption_style["highlight_color"],
        effect=caption_style["effect"],
        base_opacity=caption_style["base_opacity"],
        uppercase=caption_style["uppercase"],
        margin_v=caption_style.get("margin_v"))
    if made:
        import perf_timer
        perf_timer.start("FFmpeg")
        _subs.burn_subtitles(
            voiced, ass, final,
            alignment=caption_style["alignment"],
            fontsize=caption_style["font_size"],
            font_name=caption_style["font_name"],
            font_color=caption_style["font_color"],
            border_color=caption_style["border_color"],
            border_width=caption_style["border_width"],
            highlight_color=caption_style["highlight_color"],
            effect=caption_style["effect"],
            base_opacity=caption_style["base_opacity"],
            uppercase=caption_style["uppercase"],
            margin_v=caption_style.get("margin_v"))
        perf_timer.end("FFmpeg")
    else:
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", voiced,
             *video_encode_args(QUALITY), *faceless_audio_args(),
             *METADATA_SCRUB, "-movflags", "+faststart", final], check=True)
    log(f"   💬 {story_captions.describe(caption_style)}")
    if audio_report is not None:
        # Recorded on the module so the caller can put it in the export
        # without changing what `assemble` returns - every existing caller
        # expects a path back, and a tuple would break all of them.
        _finish_assembly.last_audio_report = audio_report
    log(f"✅ {final}")
    return final



def assemble(script: _Script, broll: list[str], durations: list[float],
             vo_wav: str, out_dir: str, log=print, music: bool = True,
             offsets: list[float] | None = None,
             shot_list: list | None = None,
             timeline=None, style=None, transcript=None) -> str:
    log("🎬 Assembling...")
    segs = []

    # A shot list replaces the per-beat clip list. Each entry already carries
    # its own length and source offset, so several shots can sit inside one
    # narration beat without the narration or the captions changing at all -
    # the total picture length is identical either way.
    if shot_list:
        segs = [os.path.join(out_dir, f"seg_{i:02d}.mp4") for i in range(len(shot_list))]

        def _build(i: int):
            import perf_timer
            perf_timer.start("Pshots")
            shot = shot_list[i]
            _segment(shot["path"], float(shot["seconds"]), segs[i],
                     push_in=(i % 2 == 0),
                     start=max(0.0, float(shot.get("start") or 0.0)))
            perf_timer.end("Pshots")

        # Segments are independent encodes, and they were the bulk of the wait
        # once most shots became real footage: 16 of them, one after another.
        # Two at a time measured 45.7s -> 26.9s for 8 segments on the 4-core
        # host; three was slower again. FACELESS_SEGMENT_CONCURRENCY=1 restores
        # the sequential build. A segment that fails in parallel (an encoder
        # session refused, say) is rebuilt on its own before the render gives up.
        workers = min(_stage_workers("FACELESS_SEGMENT_CONCURRENCY", 2), len(shot_list))
        failed = list(range(len(shot_list)))
        if workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(_build, i): i for i in failed}
                failed = []
                for future in as_completed(futures):
                    if future.exception() is not None:
                        failed.append(futures[future])
            if failed:
                log(f"   ⚠️ {len(failed)} segment(s) failed in parallel; rebuilding them one at a time")
        for i in sorted(failed):
            _build(i)
        return _finish_assembly(script, segs, vo_wav, out_dir, log, music,
                                durations, timeline=timeline, style=style)

    for i, (src, dur) in enumerate(zip(broll, durations)):
        seg = os.path.join(out_dir, f"seg_{i:02d}.mp4")
        # Absent offsets means "read from the beginning", which is exactly the
        # previous behaviour, so an uninspected render is unchanged.
        start = 0.0
        if offsets and i < len(offsets):
            try:
                start = max(0.0, float(offsets[i]))
            except (TypeError, ValueError):
                start = 0.0
        _segment(src, dur, seg, push_in=(i % 2 == 0), start=start)
        segs.append(seg)

    return _finish_assembly(script, segs, vo_wav, out_dir, log, music,
                            durations, timeline=timeline, style=style,
                            transcript=transcript)

def _slug(text: str) -> str:
    keep = "".join(c if c.isalnum() or c in " -_" else "" for c in text)
    return "_".join(keep.split())[:60] or "faceless_short"


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #

def generate_faceless_short(topic: str, out_dir: str, *, beats: int = 5,
                            voice: str = "amy", music: bool = True,
                            log=print) -> dict:
    """topic -> finished captioned vertical mp4. Returns a small result dict."""
    os.makedirs(out_dir, exist_ok=True)
    t0 = time.time()

    script = write_script(topic, beats, log)
    vo_wav, durations = synth_voice(script.beats, voice, out_dir, log)

    log("   💬 timing captions (whisper ASR alignment)...")
    transcript = None
    try:
        import transcribe_backends
        asr_res = transcribe_backends.transcribe_media(vo_wav)
        if asr_res and asr_res.get("segments") and any(s.get("words") for s in asr_res["segments"]):
            transcript = asr_res
            log("   ✅ whisper aligned exact word timestamps for voiceover")
    except Exception as asr_err:
        log(f"   ⚠️ Whisper alignment fallback ({asr_err})")

    broll, attribution = fetch_broll(
        script.beats, durations, out_dir, log, return_provenance=True, shots=True, transcript=transcript)
    attribution_json, attribution_text = stock_media.write_attributions(
        out_dir, attribution)
    final = assemble(script, broll, durations, vo_wav, out_dir, log, music, transcript=transcript)

    return {
        "video_path": final,
        "video_url": f"/videos/{os.path.basename(out_dir)}/{os.path.basename(final)}",
        "title": script.title,
        "hook": script.hook,
        "beats": [b.model_dump() for b in script.beats],
        "attribution": attribution,
        "attribution_json": attribution_json,
        "attribution_text": attribution_text,
        "duration": round(_probe_duration(final), 1),
        "elapsed": round(time.time() - t0, 1),
    }


if __name__ == "__main__":
    import sys
    topic = sys.argv[1] if len(sys.argv) > 1 else "why the ocean is salty"
    out = os.path.join(REPO_DIR, "output", f"faceless_{int(time.time())}")
    print(json.dumps(generate_faceless_short(topic, out), indent=2))
