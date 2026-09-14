"""scene_vision.py — does this clip actually show what the narration says?

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Keyword search answers "is this footage about hospitals". It cannot answer "is
someone examining a patient in it", and those are different questions: a
hospital corridor, a stock photo of a stethoscope and a doctor checking a
pulse all match the same words. This module looks at the frames.

WHY THE CHECKS ARE SEPARATE
---------------------------
A clip can fail for reasons that are not interchangeable, and collapsing them
into one boolean destroyed information that mattered. A real render rejected a
clip whose recorded reason read "two doctors in white coats are looking at and
discussing a chart" - which describes a match. It had failed on crop safety,
and nothing in the record said so.

So content, setting, crop and confidence are judged and reported separately,
and a rejection always names the check that failed.

WHY SETTING IS ITS OWN REQUIREMENT
----------------------------------
Also from a real render: a triage video accepted "crowded hallway" at
confidence 1.0 with the reason "a busy airport environment", and "computer
analyzing patient data" at 1.0 with "the dentist is analyzing dental 3D
scans". Both answered the question they were given. Neither belonged in a
hospital story, because nothing had said the setting mattered.

Confidence 1.0 is the model asserting it can see something. It is not proof
that the thing belongs in this video.

THREE STATES, ALWAYS EXACTLY ONE
--------------------------------
verified     looked at, and every check passed
rejected     looked at, and a named check failed
uninspected  not looked at - budget spent, provider down, no key, no frames

An uninspected clip is NOT a verified one. It used to become indistinguishable
from a verified clip once it was a file on disk, which is how footage nobody
had checked shipped as though it had been.

Off by default. `SCENE_VISION_ENABLED=true` turns it on.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, asdict, field, replace

log = logging.getLogger("scene_vision")

# Bumped whenever the prompt or the verdict shape changes, because a cached
# verdict from an older prompt answers a different question. Version 4 also
# retires every verdict cached under 3, which is how two known false positives
# (abstract particles and a 2D cartoon accepted as microscopy of bacteria)
# would otherwise keep being served.
PROMPT_VERSION = "4"
# Marks an answer produced under the version-4 schema, so the strict judge only
# ever runs on answers that were asked the version-4 questions.
SCHEMA_V4 = "v4"

# Pinned to a lite model rather than the "latest" alias. Classifying what is in
# a frame does not need a frontier model; the alias routes to whatever is
# newest and therefore busiest, and returned 503 "high demand" while this was
# being built; and an alias that silently changes model invalidates every
# cached verdict without the cache key noticing.
DEFAULT_MODEL = "gemini-3.1-flash-lite"

# --------------------------------------------------------------------------- #
# states and reasons
# --------------------------------------------------------------------------- #

VERIFIED = "verified"
REJECTED = "rejected"
UNINSPECTED = "uninspected"
STATES = (VERIFIED, REJECTED, UNINSPECTED)

CONTENT_MISMATCH = "content_mismatch"      # the subject or action is not there
SETTING_MISMATCH = "setting_mismatch"      # right action, wrong world
UNSAFE_CROP = "unsafe_crop"                # correct, but lost by the 9:16 crop
LOW_CONFIDENCE = "low_confidence"          # the model is guessing
PROVIDER_FAILURE = "provider_failure"      # no key, no frames, call failed
BUDGET_EXHAUSTED = "budget_exhausted"      # inspection allowance spent
SEMANTIC_CONTRADICTION = "semantic_contradiction"  # contradicts required physical/semantic state
MEDIA_MISMATCH = "media_mismatch"          # right topic, wrong medium (cartoon for footage)
PROHIBITED_SUBSTITUTE = "prohibited_substitute"  # one of the scene's excluded stand-ins
ACTION_MISMATCH = "action_mismatch"        # subject there, required action/state is not
RELATIONSHIP_MISMATCH = "relationship_mismatch"
EVIDENCE_TOO_WEAK = "evidence_too_weak"    # only contextual/metaphorical where direct is required
REASONS = (CONTENT_MISMATCH, SETTING_MISMATCH, UNSAFE_CROP, LOW_CONFIDENCE,
           PROVIDER_FAILURE, BUDGET_EXHAUSTED, SEMANTIC_CONTRADICTION,
           MEDIA_MISMATCH, PROHIBITED_SUBSTITUTE, ACTION_MISMATCH,
           RELATIONSHIP_MISMATCH, EVIDENCE_TOO_WEAK)

# --------------------------------------------------------------------------- #
# what the frames are made of
# --------------------------------------------------------------------------- #
#
# The checker used to be asked only whether the subject was "visible". A 2D
# cartoon of petri dishes and a field of abstract purple particles both passed
# that for "bacteria multiplying under a microscope" - each does contain
# something bacteria-shaped. The medium is now a separate answer, and whether a
# medium is acceptable is decided by the scene, not by the model.

MEDIA_TYPES = ("REAL_VIDEO", "REAL_PHOTOGRAPHIC", "SCIENTIFIC_IMAGING",
               "DOCUMENTARY_FOOTAGE", "ANIMATION", "CARTOON", "ILLUSTRATION",
               "ABSTRACT", "MOTION_GRAPHICS", "SCREENSHOT_UI", "PROCEDURAL",
               "UNKNOWN")
_MEDIA_FAMILY = {
    "REAL_VIDEO": "realistic", "REAL_PHOTOGRAPHIC": "realistic",
    "SCIENTIFIC_IMAGING": "realistic", "DOCUMENTARY_FOOTAGE": "realistic",
    "ANIMATION": "stylized", "CARTOON": "stylized", "ILLUSTRATION": "stylized",
    "PROCEDURAL": "stylized",
    "ABSTRACT": "abstract", "MOTION_GRAPHICS": "abstract",
    "SCREENSHOT_UI": "ui",
}
EVIDENCE_TIERS = ("DIRECT", "CONTEXTUAL", "CONCEPTUAL", "METAPHORICAL", "NONE")

# What a scene's medium requirement admits.
MEDIA_REAL = "real"                # footage or genuine imaging of the thing
MEDIA_EXPLANATORY = "explanatory"  # also visualisations, animation, diagrams
MEDIA_ANY = "any"                  # anything that carries the meaning
_ALLOWED_FAMILIES = {
    MEDIA_REAL: {"realistic"},
    MEDIA_EXPLANATORY: {"realistic", "stylized"},
    MEDIA_ANY: {"realistic", "stylized", "abstract"},
}
_ALLOWED_TIERS = {
    "": {"DIRECT"},
    "literal": {"DIRECT"},
    "conceptual": {"DIRECT", "CONTEXTUAL", "CONCEPTUAL"},
    "metaphorical": {"DIRECT", "CONTEXTUAL", "CONCEPTUAL", "METAPHORICAL"},
}


def media_family(media_type) -> str:
    """realistic / stylized / abstract / ui, or unknown."""
    return _MEDIA_FAMILY.get(str(media_type or "").strip().upper(), "unknown")


# --------------------------------------------------------------------------- #
# configuration
# --------------------------------------------------------------------------- #

def _int(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, "").strip() or default)
    except ValueError:
        return default
    return max(1, min(value, maximum))


def enabled() -> bool:
    val = os.environ.get("SCENE_VISION_ENABLED", "").strip().lower()
    if val in {"1", "true", "yes", "on"}:
        return True
    if val in {"0", "false", "no", "off"}:
        return False
    return (os.environ.get("RENDER_VISUAL_INTELLIGENCE", "false").strip().lower()
            in {"1", "true", "yes", "on"})


def model_name() -> str:
    return os.environ.get("SCENE_VISION_MODEL", "").strip() or DEFAULT_MODEL


def retries() -> int:
    """Extra attempts after a transient provider failure.

    Gemini returns 503 "this model is currently experiencing high demand"
    often enough that a single attempt left most scenes uninspected: two runs
    of a five-beat sample verified 1 and then 3 of 5, with the rest failing
    this way. A check that silently does not run is the failure this whole
    module exists to prevent, so a transient error is worth one more ask.

    Bounded to two extra attempts. Past that the demand is not a spike and
    waiting longer just makes the render slower for the same answer.
    """
    return _int("SCENE_VISION_RETRIES", 2, 4)


def max_candidates() -> int:
    return _int("SCENE_VISION_MAX_CANDIDATES", 3, 8)


def frame_count() -> int:
    return _int("SCENE_VISION_FRAMES", 6, 16)


def min_confidence() -> float:
    try:
        value = float(os.environ.get("SCENE_VISION_MIN_CONFIDENCE", "0.6"))
    except ValueError:
        return 0.6
    return min(max(value, 0.0), 1.0)


# --------------------------------------------------------------------------- #
# the contract a beat states about its visuals
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class MustShow:
    """What a beat requires to be visible, and what may not stand in for it.

    Held separately from the search query because they are different things: a
    query is what to type into a stock library, this is what has to be true of
    the result.

    `setting` exists because a correct action in the wrong world is still
    wrong. A stock library will happily return an airport for "crowded
    hallway" and a dental surgery for "analysing patient data", and both are
    honest answers to the question that was asked.
    """
    subject: str = ""
    action: str = ""
    relationship: str = ""
    setting: str = ""
    forbidden: tuple = field(default_factory=tuple)
    # literal / conceptual / metaphorical, or empty for the original
    # behaviour. A process nobody can film has no literal footage, and judging
    # a scientific visualisation of it against "show me the actual thing"
    # rejects the only correct answer there is. The check is not being
    # loosened - a conceptual shot still has to communicate THIS line - it is
    # being asked the right question.
    mode: str = ""
    # Which visual media can stand for this line: "real", "explanatory" or
    # "any". Empty means derived from `mode`: a literal line needs real
    # footage or genuine imaging, a conceptual one may use a visualisation or
    # animation, a metaphorical one anything that carries the meaning. Explicit
    # so a future scene can ask for animation on purpose without loosening
    # every literal scene.
    media: str = ""

    def media_requirement(self) -> str:
        explicit = str(self.media or "").strip().lower()
        if explicit in _ALLOWED_FAMILIES:
            return explicit
        mode = str(self.mode or "").strip().lower()
        if mode == "conceptual":
            return MEDIA_EXPLANATORY
        if mode == "metaphorical":
            return MEDIA_ANY
        return MEDIA_REAL

    def allowed_tiers(self) -> set:
        return _ALLOWED_TIERS.get(str(self.mode or "").strip().lower(), {"DIRECT"})

    def is_empty(self) -> bool:
        return not any(part.strip() for part in
                       (self.subject, self.action, self.relationship,
                        self.setting))

    def describe(self) -> str:
        lines = []
        if self.subject.strip():
            lines.append(f"Subject that must be visible: {self.subject}")
        if self.action.strip():
            lines.append(f"Action that must be happening: {self.action}")
        if self.relationship.strip():
            lines.append(f"Relationship that must be clear: {self.relationship}")
        if self.setting.strip():
            lines.append(f"Setting the footage must be in: {self.setting}")
        if self.forbidden:
            lines.append("Must NOT be any of these, even if they look similar: "
                         + ", ".join(self.forbidden))
        mode = str(self.mode or "").strip().lower()
        if mode == "conceptual":
            lines.append(
                "This line describes something that cannot be filmed. A "
                "scientific visualisation, animation or diagram that clearly "
                "communicates it COUNTS as showing it. Footage that is merely "
                "on the same topic does not.")
        elif mode == "metaphorical":
            lines.append(
                "This shot stands in for the idea rather than depicting it. "
                "Accept an image that clearly carries the meaning; reject one "
                "that is only decorative or that suggests something else.")
        media = self.media_requirement()
        if media == MEDIA_REAL:
            lines.append("Visual medium required: real camera footage or genuine "
                         "scientific imaging of the thing itself (photorealistic space "
                         "imagery counts). Animation, cartoons, illustrations, "
                         "abstract or decorative graphics do not count.")
        elif media == MEDIA_EXPLANATORY:
            lines.append("Visual medium: real footage, or an explanatory "
                         "visualisation or animation of this process. Abstract or "
                         "decorative graphics do not count.")
        return "\n".join(lines)

    def identity(self) -> str:
        """Everything that changes the question, for the cache key.

        `mode` is part of it: asking whether a clip literally shows a thing
        and asking whether it communicates it are different questions, and a
        verdict cached for one must not be served for the other.
        """
        return "|".join([self.subject, self.action, self.relationship,
                         self.setting,
                         ",".join(sorted(self.forbidden)),
                         str(self.mode or ""),
                         self.media_requirement()]).lower()


@dataclass(frozen=True)
class Verdict:
    """One state, and when it is not verified, the check that failed."""
    state: str = UNINSPECTED
    reason: str | None = None
    detail: str = ""                # what the model said it saw
    confidence: float = 0.0
    shows_subject: bool = False     # the subject/action is present
    setting_ok: bool = True         # the world is right
    crop_safe: bool = True          # survives the 9:16 centre crop
    contradicts: bool = False       # footage contradicts physical/semantic requirement
    start: float = 0.0
    end: float = 0.0
    # Version-4 evidence. Empty/default on verdicts from older answers.
    media_type: str = ""            # one of MEDIA_TYPES
    evidence_tier: str = ""         # one of EVIDENCE_TIERS
    subject_seen: str = ""          # what the model says is actually visible
    action_ok: bool = True
    relationship_ok: bool = True
    prohibited: tuple = ()          # excluded stand-ins found in the frames
    # Served from the content-addressed verdict cache rather than the model.
    # A caller counting provider spend has to tell the two apart: a warm cache
    # inspects just as many candidates for none of the cost, and conflating
    # them makes a second run look like a cheaper algorithm.
    cached: bool = False

    @property
    def inspected(self) -> bool:
        return self.state in (VERIFIED, REJECTED)

    def usable(self) -> bool:
        return self.state == VERIFIED and not self.contradicts

    def needs_review(self) -> bool:
        """Rejected or uninspected: either way nobody confirmed this scene.

        Uninspected counts. A clip that shipped because the inspection budget
        ran out has exactly as little evidence behind it as one that was never
        looked at for any other reason.
        """
        return self.state != VERIFIED

    def as_evidence(self) -> dict:
        data = asdict(self)
        data["inspected"] = self.inspected
        data["needsReview"] = self.needs_review()
        data["promptVersion"] = PROMPT_VERSION
        data["model"] = model_name()
        data["explanation"] = explain(self)
        return data


def status(verdict) -> str:
    """One flat string for downstream UI and export logic.

    `state` and `reason` are two fields, and every consumer was recombining
    them - which is how "uninspected because the budget ran out" and
    "verified" came to be treated alike by anything that only checked whether
    a clip existed. A forced fallback has to be nameable in a single token or
    it will eventually be read as approval.
    """
    if verdict is None:
        return "unverified_not_inspected"
    if verdict.state == VERIFIED:
        return "verified"
    if verdict.state == REJECTED:
        return "rejected"
    if verdict.reason == BUDGET_EXHAUSTED:
        return "unverified_budget_exhausted"
    if verdict.reason == PROVIDER_FAILURE:
        return "unverified_provider_failure"
    return "unverified_not_inspected"


def uninspected(reason: str, detail: str = "") -> Verdict:
    """A clip nobody looked at, and why not."""
    return Verdict(state=UNINSPECTED, reason=reason,
                   detail=detail or reason.replace("_", " "))


NOT_INSPECTED = uninspected(PROVIDER_FAILURE, "verification did not run")


# --------------------------------------------------------------------------- #
# frame sampling
# --------------------------------------------------------------------------- #

def sample_times(duration: float, count: int) -> list:
    """Evenly spaced sample points, avoiding the very first and last frames.

    The edges are skipped deliberately: the opening frame is a fade or a title
    on a large fraction of real footage, and the closing frame is often black.
    """
    if duration <= 0 or count <= 0:
        return []
    span = duration / (count + 1)
    return [round(span * (i + 1), 3) for i in range(count)]


def extract_frames(path: str, times: list, width: int = 512) -> list:
    """JPEG bytes at the given source times. Returns [(seconds, bytes)]."""
    try:
        import cv2
    except ImportError:                      # pragma: no cover - env specific
        return []
    frames = []
    capture = cv2.VideoCapture(path)
    try:
        if not capture.isOpened():
            return []
        for seconds in times:
            capture.set(cv2.CAP_PROP_POS_MSEC, seconds * 1000.0)
            ok, frame = capture.read()
            if not ok or frame is None:
                continue
            height, source_width = frame.shape[:2]
            if source_width > width:
                scaled = cv2.resize(
                    frame, (width, max(2, int(height * width / source_width))),
                    interpolation=cv2.INTER_AREA)
            else:
                scaled = frame
            ok, buffer = cv2.imencode(".jpg", scaled,
                                      [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                frames.append((seconds, buffer.tobytes()))
    finally:
        capture.release()
    return frames


# --------------------------------------------------------------------------- #
# the question
# --------------------------------------------------------------------------- #

PROMPT = """You are judging whether this visual can actually represent the
requested scene in a factual short video - not whether it is merely related to
the words in the requirement. You see frames sampled from one clip, in order,
each labelled with its time in seconds.

THE SCENE REQUIRES:
{requirement}

STORY CONTEXT - the clip has to belong in this:
{context}

Judge only what is visible. Titles, filenames and search words are not
evidence. Describe first, then answer each field as a separate judgement.

subject_seen        what is actually in the frames, in a few words.
media_type          the visual medium:
  REAL_VIDEO          camera footage, or imagery indistinguishable from it
                      (photorealistic Earth or space imagery counts)
  REAL_PHOTOGRAPHIC   a real photograph
  SCIENTIFIC_IMAGING  genuine microscope, telescope, satellite or medical imaging
  DOCUMENTARY_FOOTAGE archival or documentary camera footage
  ANIMATION           visibly computer-animated or 3D-rendered (idealised
                      shapes, glowing CGI objects)
  CARTOON             flat 2D cartoon or animated drawing
  ILLUSTRATION        a drawing, diagram or infographic, or a photo of one
  ABSTRACT            decorative particles, bokeh, textures or patterns that
                      depict nothing specific
  MOTION_GRAPHICS     text, titles, logos or designed graphic elements
  SCREENSHOT_UI       software or website screens
  PROCEDURAL          generated gradients or shapes
  UNKNOWN             you cannot tell
subject_match       the required subject ITSELF is visible - not something that
                    resembles it, a model or drawing of it, or people and
                    equipment associated with it.
action_match        the required action or state is visibly happening. True if
                    none is required.
setting_match       the footage is in the required setting. False if you cannot
                    confirm it. True if none is required.
relationship_match  the required relationship is visible. True if none is required.
prohibited_present  every "must NOT be" item that appears in the frames, copied
                    from the list; empty if none.
evidence_tier       DIRECT (shows the thing itself), CONTEXTUAL (its surroundings
                    or effects), CONCEPTUAL (an explanatory visualisation),
                    METAPHORICAL (a stand-in for the idea), NONE.
contradicts         true if the footage contradicts the requirement or story
                    (liquid for frozen, daylight for darkness, land for deep sea,
                    a lit scene for no light).
crop_safe           false if the important subject would be cut off by a centre
                    crop to a tall 9:16 frame.
confidence          0 to 1 for what you actually see; below 0.5 when inferring.
start, end          seconds between which the requirement is visible, from the
                    frame labels.
detail              one sentence: what you saw, where, in what medium, and which
                    check failed if any.
"""


def _schema():
    from typing import Literal

    from pydantic import BaseModel, Field

    # Field order is deliberate: the model states what it sees and what medium
    # it is before it is asked whether that matches.
    class SceneAnswer(BaseModel):
        subject_seen: str = Field(description="What is actually visible.")
        media_type: Literal[MEDIA_TYPES] = Field(description="Visual medium.")
        subject_match: bool = Field(description="The required subject itself is visible.")
        action_match: bool = Field(description="Required action/state visible (true if none).")
        setting_match: bool = Field(description="Required setting confirmed (true if none).")
        relationship_match: bool = Field(description="Required relationship visible (true if none).")
        prohibited_present: list[str] = Field(default_factory=list,
                                              description="Excluded items visible.")
        evidence_tier: Literal[EVIDENCE_TIERS] = Field(description="Strength of evidence.")
        contradicts: bool = Field(description="Contradicts the requirement or story.")
        crop_safe: bool = Field(description="Survives a centre 9:16 crop.")
        confidence: float = Field(description="0 to 1, strict.")
        start: float = Field(default=0.0)
        end: float = Field(default=0.0)
        detail: str = Field(default="")

    return SceneAnswer


def _ask(frames: list, requirement: str, context: str, api_key: str) -> dict:
    """One vision call. Split out so tests can stub it without a network."""
    from google import genai
    from google.genai import types as genai_types

    client = genai.Client(api_key=api_key, http_options=genai_types.HttpOptions(timeout=60000))
    parts = []
    for seconds, blob in frames:
        parts.append(genai_types.Part.from_text(text=f"t={seconds:.2f}s"))
        parts.append(genai_types.Part.from_bytes(data=blob,
                                                 mime_type="image/jpeg"))
    response = client.models.generate_content(
        model=model_name(),
        contents=parts + [PROMPT.format(requirement=requirement,
                                        context=context or "(none given)")],
        config=genai_types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=_schema(),
        ))
    answer = json.loads(response.text) or {}
    answer["_schema"] = SCHEMA_V4
    return answer


def inspect_frames(frames: list, must_show: MustShow, context: str, api_key: str,
                   return_raw: bool = False):
    """One uncached inspection of already-extracted frames.

    The exact call and judge `verify` uses, exposed so the evaluation set can
    measure production behaviour rather than a copy of it. Raises on provider
    errors; `verify` is the entry point that turns those into UNINSPECTED.
    """
    raw = _ask(frames, must_show.describe(), context, api_key)
    verdict = _judge(raw, frames, must_show)
    return (verdict, raw) if return_raw else verdict


# --------------------------------------------------------------------------- #
# caching
# --------------------------------------------------------------------------- #

def cache_key(path: str, must_show: MustShow, context: str = "",
              aspect: str = "9:16", frames: int | None = None) -> str:
    """Content-addressed, and versioned by everything that changes the answer.

    A clip suitable for one narration is wrong for another, so the requirement,
    the story context, the crop the answer was judged against, the model, the
    prompt version, the sampling density and the confidence floor all
    participate. Keying on the asset alone would serve one line's verdict to a
    different line.
    """
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            digest.update(handle.read(1024 * 1024))
            digest.update(str(os.path.getsize(path)).encode())
    except OSError:
        digest.update(path.encode())
    for part in (must_show.identity(), (context or "").lower().strip(),
                 aspect, PROMPT_VERSION, model_name(),
                 str(frames if frames is not None else frame_count()),
                 f"{min_confidence():.3f}"):
        digest.update(b"\x00")
        digest.update(str(part).encode())
    return digest.hexdigest()


def _cache_path(cache_dir: str, key: str) -> str:
    return os.path.join(cache_dir, f"vision-{key}.json")


def _load(cache_dir: str, key: str):
    try:
        with open(_cache_path(cache_dir, key), "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _store(cache_dir: str, key: str, verdict: Verdict) -> None:
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with open(_cache_path(cache_dir, key), "w", encoding="utf-8") as handle:
            json.dump(asdict(verdict), handle)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# the entry point
# --------------------------------------------------------------------------- #

def verify(path: str, must_show: MustShow, cache_dir: str,
           duration: float = 0.0, log_fn=None, context: str = "") -> Verdict:
    """Inspect one clip against one requirement.

    Never raises. Every failure returns an UNINSPECTED verdict naming why,
    which is truthful and lets the caller fall back to ranking. Refusing to
    render because a vision call failed would be a worse product than
    rendering the keyword match - but the result must not then be recorded as
    though it had been checked.
    """
    say = log_fn or (lambda message: None)
    if not enabled() or must_show.is_empty():
        return uninspected(PROVIDER_FAILURE, "verification not enabled")

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        say("   scene check skipped: no Gemini key")
        return uninspected(PROVIDER_FAILURE, "no api key")

    key = cache_key(path, must_show, context)
    stored = _load(cache_dir, key)
    if stored:
        try:
            # Marked as a cache hit on the way out, so a caller counting
            # provider calls does not bill for one that never happened.
            return replace(Verdict(**stored), cached=True)
        except TypeError:
            pass                              # shape drift; re-inspect

    times = sample_times(duration or _probe_duration(path), frame_count())
    frames = extract_frames(path, times)
    if not frames:
        say("   scene check skipped: no frames could be read")
        return uninspected(PROVIDER_FAILURE, "no frames could be read")

    raw = None
    attempts = retries() + 1
    for attempt in range(attempts):
        try:
            raw = _ask(frames, must_show.describe(), context, api_key)
            break
        except Exception as exc:              # provider, network, parse
            if _is_transient(exc) and attempt + 1 < attempts:
                # Short, increasing pause. A demand spike clears in seconds;
                # anything longer is not worth holding a render for.
                time.sleep(1.5 * (attempt + 1))
                continue
            say(f"   scene check unavailable: {type(exc).__name__}"
                f"{' (retried)' if attempt else ''}")
            return uninspected(PROVIDER_FAILURE, type(exc).__name__)
    if raw is None:
        return uninspected(PROVIDER_FAILURE, "no answer from the provider")

    verdict = _judge(raw, frames, must_show)
    _store(cache_dir, key, verdict)
    return verdict


def _is_transient(exc: Exception) -> bool:
    """Worth asking again, as opposed to a bad request that will always fail.

    Matched on the status code in the message rather than the exception class,
    because the client wraps several of these into one ServerError type and a
    404 for an unknown model must not be retried three times.
    """
    text = f"{type(exc).__name__} {exc}"
    if any(code in text for code in ("429", "500", "502", "503", "504")):
        return True
    return any(word in text.lower()
               for word in ("unavailable", "timeout", "temporarily",
                            "high demand", "overloaded"))


def _significant_words(text: str) -> set:
    import re
    stop = {"with", "from", "that", "this", "into", "onto", "over", "under",
            "near", "their", "there", "without", "being", "other"}
    return {w for w in re.findall(r"[a-z]+", str(text or "").lower())
            if len(w) > 3 and w not in stop}


def _matched_prohibited(listed, forbidden) -> tuple:
    """Excluded items the model reported, kept only if they are the scene's own.

    The model may paraphrase ("a scuba diver" for "scuba divers on a shallow
    reef"), so a reported item counts when it shares a significant word with
    a forbidden entry. Anything it lists that the scene never excluded is
    ignored: only the server's requirement can make something prohibited.
    """
    found = []
    for item in listed or []:
        words = _significant_words(item)
        for entry in forbidden or ():
            if words & _significant_words(entry):
                found.append(str(entry))
                break
    return tuple(dict.fromkeys(found))


def _judge(raw: dict, frames: list, must_show: MustShow | None = None) -> Verdict:
    """Turn one model answer into a state and, on failure, the failed check.

    Model output is untrusted input, so everything is clamped into the frames
    actually sent. The check ORDER decides which reason is reported when more
    than one fails, and runs from most fundamental to most incidental: it is
    more useful to be told the action is absent than that the crop is unsafe
    on footage that was wrong anyway.

    Answers produced under the version-4 schema are judged by `_judge_v4`,
    whose rules the server enforces whatever confidence the model reports.
    """
    if must_show is not None and isinstance(raw, dict) and raw.get("_schema") == SCHEMA_V4:
        return _judge_v4(raw, frames, must_show)
    first, last = frames[0][0], frames[-1][0]

    def number(name, fallback):
        try:
            return float(raw.get(name, fallback))
        except (TypeError, ValueError):
            return fallback

    start = min(max(number("start", first), 0.0), last)
    end = min(max(number("end", last), start), last)
    if end <= start:
        start, end = first, last

    shows = bool(raw.get("shows_subject"))
    setting_ok = bool(raw.get("setting_ok", True))
    crop_safe = bool(raw.get("crop_safe", True))
    confidence = min(max(number("confidence", 0.0), 0.0), 1.0)
    detail = str(raw.get("detail") or "")[:300]
    contradicts = bool(raw.get("contradicts", False))

    common = dict(detail=detail, confidence=confidence, shows_subject=shows,
                  setting_ok=setting_ok, crop_safe=crop_safe,
                  start=round(start, 3), end=round(end, 3),
                  contradicts=contradicts)

    if contradicts:
        return Verdict(state=REJECTED, reason=SEMANTIC_CONTRADICTION, **common)
    if not shows:
        return Verdict(state=REJECTED, reason=CONTENT_MISMATCH, **common)
    if not setting_ok:
        return Verdict(state=REJECTED, reason=SETTING_MISMATCH, **common)
    if not crop_safe:
        return Verdict(state=REJECTED, reason=UNSAFE_CROP, **common)
    if confidence < min_confidence():
        return Verdict(state=REJECTED, reason=LOW_CONFIDENCE, **common)
    return Verdict(state=VERIFIED, reason=None, **common)


def _judge_v4(raw: dict, frames: list, must_show: MustShow) -> Verdict:
    """Deterministic rules over a structured answer.

    Each rule is a hard stop: a confidence of 1.0 cannot carry a clip past a
    wrong medium, an excluded stand-in, or a missing subject, action or
    setting. Missing answers count against the clip - a field the model did
    not fill in is not evidence that the check passed.
    """
    first, last = frames[0][0], frames[-1][0]

    def number(name, fallback):
        try:
            return float(raw.get(name, fallback))
        except (TypeError, ValueError):
            return fallback

    def flag(name):
        return raw.get(name) is True

    start = min(max(number("start", first), 0.0), last)
    end = min(max(number("end", last), start), last)
    if end <= start:
        start, end = first, last

    media_type = str(raw.get("media_type") or "UNKNOWN").strip().upper()
    if media_type not in MEDIA_TYPES:
        media_type = "UNKNOWN"
    tier = str(raw.get("evidence_tier") or "NONE").strip().upper()
    if tier not in EVIDENCE_TIERS:
        tier = "NONE"
    subject_ok = flag("subject_match")
    action_ok = flag("action_match") or not must_show.action.strip()
    setting_ok = flag("setting_match") or not must_show.setting.strip()
    relationship_ok = flag("relationship_match") or not must_show.relationship.strip()
    prohibited = _matched_prohibited(raw.get("prohibited_present"), must_show.forbidden)
    contradicts = flag("contradicts")
    crop_safe = raw.get("crop_safe") is not False
    confidence = min(max(number("confidence", 0.0), 0.0), 1.0)
    detail = str(raw.get("detail") or "")[:300]

    common = dict(detail=detail, confidence=confidence,
                  shows_subject=subject_ok and action_ok, setting_ok=setting_ok,
                  crop_safe=crop_safe, start=round(start, 3), end=round(end, 3),
                  contradicts=contradicts, media_type=media_type,
                  evidence_tier=tier, subject_seen=str(raw.get("subject_seen") or "")[:160],
                  action_ok=action_ok, relationship_ok=relationship_ok,
                  prohibited=prohibited)

    def rejected(reason):
        return Verdict(state=REJECTED, reason=reason, **common)

    if contradicts:
        return rejected(SEMANTIC_CONTRADICTION)
    if prohibited:
        return rejected(PROHIBITED_SUBSTITUTE)
    if media_family(media_type) not in _ALLOWED_FAMILIES[must_show.media_requirement()]:
        return rejected(MEDIA_MISMATCH)
    if not subject_ok:
        return rejected(CONTENT_MISMATCH)
    if not action_ok:
        return rejected(ACTION_MISMATCH)
    if not setting_ok:
        return rejected(SETTING_MISMATCH)
    if not relationship_ok:
        return rejected(RELATIONSHIP_MISMATCH)
    if tier not in must_show.allowed_tiers():
        return rejected(EVIDENCE_TOO_WEAK)
    if not crop_safe:
        return rejected(UNSAFE_CROP)
    if confidence < min_confidence():
        return rejected(LOW_CONFIDENCE)
    return Verdict(state=VERIFIED, reason=None, **common)


_LABELS = {
    MEDIA_MISMATCH: "wrong visual medium for this scene (e.g. cartoon or abstract graphics for real footage)",
    PROHIBITED_SUBSTITUTE: "shows one of the scene's excluded substitutes",
    ACTION_MISMATCH: "the required action or state is not visible",
    RELATIONSHIP_MISMATCH: "the required relationship is not visible",
    EVIDENCE_TOO_WEAK: "only indirect evidence where the scene needs the thing itself",
    SEMANTIC_CONTRADICTION: "footage contradicts the physical/semantic requirement",
    CONTENT_MISMATCH: "does not show the required subject or action",
    SETTING_MISMATCH: "wrong setting for this story",
    UNSAFE_CROP: "subject would be lost by the vertical crop",
    LOW_CONFIDENCE: "the model was not confident enough",
    PROVIDER_FAILURE: "verification could not run",
    BUDGET_EXHAUSTED: "inspection budget spent before this candidate",
}


def explain(verdict: Verdict) -> str:
    """One line naming the failed check, for a log or a review screen."""
    if verdict.state == VERIFIED:
        return f"verified ({verdict.confidence:.2f}): {verdict.detail}"
    label = _LABELS.get(verdict.reason or "", verdict.reason or "unknown")
    suffix = f" - {verdict.detail}" if verdict.detail else ""
    return f"{verdict.state}: {label}{suffix}"


def _probe_duration(path: str) -> float:
    import subprocess
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=30).stdout.strip()
        return float(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0
