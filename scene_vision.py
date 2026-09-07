"""scene_vision.py — does this clip actually show what the narration says?

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Keyword search answers "is this footage about hospitals". It cannot answer "is
someone examining a patient in it", and those are different questions: a
hospital corridor, a stock photo of a stethoscope and a doctor checking a
pulse all match the same words. This module looks at the frames and answers
the second question.

WHAT IT RETURNS THAT SEARCH CANNOT
----------------------------------
* Whether the required action is actually depicted, with a reason.
* WHERE in the clip it happens. The pipeline otherwise reads from the first
  seconds, which for archival film is a title card and for stock is usually
  an establishing beat before anything happens.
* Whether the subject survives the centre crop to 9:16. A wide two-shot can
  depict the action perfectly and lose both people once cropped to vertical.

BOUNDS, BECAUSE THIS SPENDS MONEY AND TIME
------------------------------------------
Every knob is capped and every cap is an environment variable. A verification
pass that can run unbounded on a queue of jobs is a bill, not a feature. The
per-job ceiling remains the worker's timeout; these are the inner limits.

Off by default. `SCENE_VISION_ENABLED=true` turns it on, and with it off the
pipeline behaves exactly as it did before.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, asdict

log = logging.getLogger("scene_vision")

# Bumped whenever the prompt or the verdict shape changes, because a cached
# verdict from an older prompt answers a different question.
PROMPT_VERSION = "1"

# Pinned to a lite model rather than the "latest" alias. Three reasons:
# classifying what is in a frame does not need a frontier model; the alias
# routes to whatever is newest and therefore busiest, and returned
# 503 "this model is currently experiencing high demand" while this was being
# built; and an alias that silently changes model invalidates every cached
# verdict without the cache key noticing, because the key records the name it
# was given rather than the model that answered. hook_grounding.py already
# defaults to the same family.
DEFAULT_MODEL = "gemini-3.1-flash-lite"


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
    """Off unless explicitly switched on."""
    return (os.environ.get("SCENE_VISION_ENABLED", "false").strip().lower()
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
    """How many clips may be inspected for one beat."""
    return _int("SCENE_VISION_MAX_CANDIDATES", 3, 8)


def frame_count() -> int:
    """Frames sampled per clip. Too few and a brief action is missed between
    samples; too many and each call costs more for little added certainty."""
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
    """What a beat requires to be visible. Empty fields are not requirements.

    Held separately from the search query because they are different things: a
    query is what to type into a stock library, this is what has to be true of
    the result.
    """
    subject: str = ""
    action: str = ""
    relationship: str = ""

    def is_empty(self) -> bool:
        return not any((self.subject.strip(), self.action.strip(),
                        self.relationship.strip()))

    def describe(self) -> str:
        parts = [p for p in (self.subject, self.action, self.relationship)
                 if p and p.strip()]
        return "; ".join(parts)


@dataclass(frozen=True)
class Verdict:
    """The answer, including the honest negative cases."""
    shows: bool
    confidence: float
    reason: str
    start: float = 0.0          # source seconds where the action begins
    end: float = 0.0            # source seconds where it has completed
    crop_safe: bool = True      # subject survives the centre 9:16 crop
    inspected: bool = False     # False when verification did not run at all

    def usable(self) -> bool:
        return (self.shows and self.crop_safe
                and self.confidence >= min_confidence())

    def as_evidence(self) -> dict:
        data = asdict(self)
        data["promptVersion"] = PROMPT_VERSION
        data["model"] = model_name()
        return data


NOT_INSPECTED = Verdict(shows=True, confidence=0.0, reason="not inspected",
                        inspected=False)


# --------------------------------------------------------------------------- #
# frame sampling
# --------------------------------------------------------------------------- #

def sample_times(duration: float, count: int) -> list:
    """Evenly spaced sample points, avoiding the very first and last frames.

    The edges are skipped deliberately: the opening frame is a fade or a title
    on a large fraction of real footage, and the closing frame is often black.
    Neither tells you anything about the action.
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

PROMPT = """You are checking whether a stock clip can illustrate one line of a
short video. You are shown frames sampled from the clip, in order, each labelled
with its time in seconds.

The line requires this to be visible:
{requirement}

Answer only about what you can see. Judging by the caption or the filename is
the mistake this check exists to prevent.

shows        true only if the required action or subject is genuinely visible.
             A related setting is not enough: a hospital corridor does not show
             a doctor examining a patient.
confidence   0 to 1. Be strict. Use below 0.5 when you are inferring rather
             than seeing.
start, end   the seconds between which the required thing is visible, taken
             from the frame labels. Give the widest range that stays true, and
             leave the action room to complete rather than clipping it.
crop_safe    the video will be centre-cropped to a tall 9:16 frame. False if
             the important subject sits near the left or right edge and would
             be cut off.
reason       one short sentence naming what you actually saw.
"""


class _Answer:
    """Response schema. Defined lazily so pydantic stays an import-time
    dependency of the caller rather than of this module."""

    @staticmethod
    def model():
        from pydantic import BaseModel, Field

        class SceneAnswer(BaseModel):
            shows: bool = Field(description="Is the required thing visible?")
            confidence: float = Field(description="0 to 1, strict.")
            start: float = Field(default=0.0, description="Source seconds.")
            end: float = Field(default=0.0, description="Source seconds.")
            crop_safe: bool = Field(default=True)
            reason: str = Field(default="")

        return SceneAnswer


def _ask(frames: list, requirement: str, api_key: str) -> dict:
    """One vision call. Split out so tests can stub it without a network."""
    from google import genai
    from google.genai import types as genai_types

    client = genai.Client(api_key=api_key)
    parts = []
    for seconds, blob in frames:
        parts.append(genai_types.Part.from_text(text=f"t={seconds:.2f}s"))
        parts.append(genai_types.Part.from_bytes(data=blob,
                                                 mime_type="image/jpeg"))
    response = client.models.generate_content(
        model=model_name(),
        contents=parts + [PROMPT.format(requirement=requirement)],
        config=genai_types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=_Answer.model(),
        ))
    return json.loads(response.text) or {}


# --------------------------------------------------------------------------- #
# caching
# --------------------------------------------------------------------------- #

def cache_key(path: str, must_show: MustShow) -> str:
    """Content-addressed, and versioned by prompt and model.

    Keyed on the file's bytes rather than its URL so the same asset reached
    through two providers is inspected once, and so a re-download that differs
    is not served a stale verdict.
    """
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            # A prefix is enough to identify an asset and keeps this cheap on
            # a large file; the size is mixed in to separate truncated copies.
            digest.update(handle.read(1024 * 1024))
            digest.update(str(os.path.getsize(path)).encode())
    except OSError:
        digest.update(path.encode())
    digest.update(b"\x00")
    digest.update(must_show.describe().lower().encode())
    digest.update(f"\x00{PROMPT_VERSION}\x00{model_name()}".encode())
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
           duration: float = 0.0, log_fn=None) -> Verdict:
    """Inspect one clip against one requirement.

    Never raises. Every failure - no key, no frames, a model error, a response
    that does not parse - returns NOT_INSPECTED, which is truthful and lets the
    caller fall back to the ranking it would have used anyway. Refusing to
    render because a vision call failed would be a worse product than rendering
    the keyword match.
    """
    say = log_fn or (lambda message: None)
    if not enabled() or must_show.is_empty():
        return NOT_INSPECTED

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        say("   scene check skipped: no Gemini key")
        return NOT_INSPECTED

    key = cache_key(path, must_show)
    cached = _load(cache_dir, key)
    if cached:
        try:
            return Verdict(**cached)
        except TypeError:
            pass                              # shape drift; re-inspect

    times = sample_times(duration or _probe_duration(path), frame_count())
    frames = extract_frames(path, times)
    if not frames:
        say("   scene check skipped: no frames could be read")
        return NOT_INSPECTED

    raw = None
    attempts = retries() + 1
    for attempt in range(attempts):
        try:
            raw = _ask(frames, must_show.describe(), api_key)
            break
        except Exception as exc:              # provider, network, parse
            transient = _is_transient(exc)
            if transient and attempt + 1 < attempts:
                # Short, increasing pause. A demand spike clears in seconds;
                # anything longer is not worth holding a render for.
                time.sleep(1.5 * (attempt + 1))
                continue
            say(f"   scene check unavailable: {type(exc).__name__}"
                f"{' (retried)' if attempt else ''}")
            return NOT_INSPECTED
    if raw is None:
        return NOT_INSPECTED

    verdict = _coerce(raw, frames)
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


def _coerce(raw: dict, frames: list) -> Verdict:
    """Model output is untrusted. Clamp it into the frames we actually sent."""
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
    return Verdict(
        shows=bool(raw.get("shows")),
        confidence=min(max(number("confidence", 0.0), 0.0), 1.0),
        reason=str(raw.get("reason") or "")[:300],
        start=round(start, 3), end=round(end, 3),
        crop_safe=bool(raw.get("crop_safe", True)),
        inspected=True)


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
