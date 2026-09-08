"""Visual verification: does the clip show the action, and where?

FIRST-PARTY TEST.

Keyword search cannot distinguish a hospital corridor from a doctor examining
a patient — both match the same words. This module looks at frames instead.
Everything below is about the ways that check must fail safely, because it
spends money, calls a third party, and sits in the middle of a render.
"""

import json

import pytest

import scene_vision
from scene_vision import MustShow, Verdict


DOCTOR = MustShow(subject="a doctor and a patient",
                  action="the doctor examining the patient",
                  relationship="doctor treating patient")


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv("SCENE_VISION_ENABLED", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")


@pytest.fixture()
def frames(monkeypatch):
    """Six frames spanning 12 seconds, without touching OpenCV."""
    made = [(2.0, b"a"), (4.0, b"b"), (6.0, b"c"),
            (8.0, b"d"), (10.0, b"e"), (12.0, b"f")]
    monkeypatch.setattr(scene_vision, "extract_frames", lambda *a, **k: made)
    monkeypatch.setattr(scene_vision, "_probe_duration", lambda p: 14.0)
    return made


def _answer(monkeypatch, **fields):
    base = {"shows_subject": True, "confidence": 0.9, "start": 4.0, "end": 9.0,
            "crop_safe": True, "detail": "a clinician leans over a bed"}
    base.update(fields)
    monkeypatch.setattr(scene_vision, "_ask", lambda *a, **k: base)
    return base


# --------------------------------------------------------------------------- #
# the switch
# --------------------------------------------------------------------------- #

def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("SCENE_VISION_ENABLED", raising=False)
    assert scene_vision.enabled() is False


def test_when_off_nothing_is_inspected(tmp_path, monkeypatch, frames):
    monkeypatch.setenv("SCENE_VISION_ENABLED", "false")
    monkeypatch.setattr(scene_vision, "_ask",
                        lambda *a, **k: pytest.fail("must not call the model"))
    verdict = scene_vision.verify("clip.mp4", DOCTOR, str(tmp_path))
    assert verdict.inspected is False


def test_an_empty_requirement_is_not_inspected(tmp_path, frames, monkeypatch):
    monkeypatch.setattr(scene_vision, "_ask",
                        lambda *a, **k: pytest.fail("nothing to check"))
    assert scene_vision.verify("c.mp4", MustShow(), str(tmp_path)).inspected is False


def test_no_api_key_is_not_inspected(tmp_path, monkeypatch, frames):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert scene_vision.verify("c.mp4", DOCTOR, str(tmp_path)).inspected is False


# --------------------------------------------------------------------------- #
# failing safe
# --------------------------------------------------------------------------- #

def test_a_model_error_does_not_raise(tmp_path, monkeypatch, frames):
    """A failed vision call must not fail the render. Falling back to the
    keyword match is a worse video; refusing to produce one is no video."""
    def explode(*a, **k):
        raise RuntimeError("provider exploded")
    monkeypatch.setattr(scene_vision, "_ask", explode)

    verdict = scene_vision.verify("c.mp4", DOCTOR, str(tmp_path))
    assert verdict.inspected is False
    assert verdict.state == scene_vision.UNINSPECTED, \
        "an uninspected clip must not be treated as rejected"


def test_unreadable_frames_are_not_inspected(tmp_path, monkeypatch):
    monkeypatch.setattr(scene_vision, "extract_frames", lambda *a, **k: [])
    monkeypatch.setattr(scene_vision, "_probe_duration", lambda p: 10.0)
    assert scene_vision.verify("c.mp4", DOCTOR, str(tmp_path)).inspected is False


def test_not_inspected_is_never_counted_as_usable_evidence():
    """It says shows=True so the pipeline proceeds, but confidence 0 keeps it
    from being presented as a verified match."""
    assert scene_vision.NOT_INSPECTED.usable() is False


# --------------------------------------------------------------------------- #
# the verdict
# --------------------------------------------------------------------------- #

def test_a_confident_match_is_usable(tmp_path, monkeypatch, frames):
    _answer(monkeypatch)
    verdict = scene_vision.verify("c.mp4", DOCTOR, str(tmp_path))
    assert verdict.usable() and verdict.inspected


def test_a_refusal_is_respected(tmp_path, monkeypatch, frames):
    _answer(monkeypatch, shows_subject=False,
        detail="an empty corridor")
    verdict = scene_vision.verify("c.mp4", DOCTOR, str(tmp_path))
    assert verdict.usable() is False
    assert "corridor" in verdict.detail
    assert verdict.reason == scene_vision.CONTENT_MISMATCH


def test_low_confidence_is_not_usable(tmp_path, monkeypatch, frames):
    """Low confidence is a real state, not a rounding error. Treating a guess
    as a match is how a generic clip gets sold as an exact one."""
    _answer(monkeypatch, confidence=0.3)
    assert scene_vision.verify("c.mp4", DOCTOR, str(tmp_path)).usable() is False


def test_a_subject_lost_by_the_vertical_crop_is_not_usable(tmp_path, monkeypatch, frames):
    """A wide two-shot can depict the action perfectly and still lose both
    people once cropped to 9:16."""
    _answer(monkeypatch, crop_safe=False)
    assert scene_vision.verify("c.mp4", DOCTOR, str(tmp_path)).usable() is False


def test_the_interval_is_returned_so_reading_need_not_start_at_zero(
        tmp_path, monkeypatch, frames):
    """The whole point of asking where. The pipeline otherwise reads the first
    seconds, which is a title card on archival film and an establishing beat
    on most stock."""
    _answer(monkeypatch, start=4.0, end=9.0)
    verdict = scene_vision.verify("c.mp4", DOCTOR, str(tmp_path))
    assert (verdict.start, verdict.end) == (4.0, 9.0)


# --------------------------------------------------------------------------- #
# the model's answer is untrusted input
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("start,end", [
    (-50.0, 9.0),        # before the clip
    (4.0, 9999.0),       # past the end
    (9.0, 4.0),          # inverted
    (5.0, 5.0),          # empty
])
def test_out_of_range_intervals_are_clamped_into_the_sampled_span(
        tmp_path, monkeypatch, frames, start, end):
    _answer(monkeypatch, start=start, end=end)
    verdict = scene_vision.verify("c.mp4", DOCTOR, str(tmp_path))
    assert 0.0 <= verdict.start < verdict.end <= frames[-1][0]


@pytest.mark.parametrize("value", [1.7, -2.0, "high", None])
def test_confidence_is_clamped_to_a_probability(tmp_path, monkeypatch, frames, value):
    _answer(monkeypatch, confidence=value)
    assert 0.0 <= scene_vision.verify("c.mp4", DOCTOR, str(tmp_path)).confidence <= 1.0


def test_a_garbage_response_does_not_raise(tmp_path, monkeypatch, frames):
    monkeypatch.setattr(scene_vision, "_ask", lambda *a, **k: {"nonsense": True})
    verdict = scene_vision.verify("c.mp4", DOCTOR, str(tmp_path))
    assert verdict.state == scene_vision.REJECTED
    assert verdict.inspected is True


def test_an_overlong_reason_is_truncated(tmp_path, monkeypatch, frames):
    _answer(monkeypatch, detail="x" * 5000)
    assert len(scene_vision.verify("c.mp4", DOCTOR,
                                   str(tmp_path)).detail) <= 300


# --------------------------------------------------------------------------- #
# sampling
# --------------------------------------------------------------------------- #

def test_sampling_avoids_the_first_and_last_frame():
    """The opening frame is a fade or a title on a lot of real footage and the
    closing frame is often black. Neither says anything about the action."""
    times = scene_vision.sample_times(10.0, 4)
    assert times[0] > 0.0
    assert times[-1] < 10.0
    assert times == sorted(times)


@pytest.mark.parametrize("duration,count", [(0, 6), (-1, 6), (10, 0)])
def test_degenerate_sampling_returns_nothing(duration, count):
    assert scene_vision.sample_times(duration, count) == []


# --------------------------------------------------------------------------- #
# caching
# --------------------------------------------------------------------------- #

def test_a_second_look_at_the_same_clip_does_not_call_the_model(
        tmp_path, monkeypatch, frames):
    calls = []
    monkeypatch.setattr(scene_vision, "_ask",
                        lambda *a, **k: calls.append(1) or
                        {"shows": True, "confidence": 0.9, "start": 2, "end": 6})
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"some video bytes")

    scene_vision.verify(str(clip), DOCTOR, str(tmp_path))
    scene_vision.verify(str(clip), DOCTOR, str(tmp_path))
    assert len(calls) == 1


def test_a_different_requirement_is_a_different_question(tmp_path):
    """Same clip, different requirement, so the cached answer does not apply."""
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"bytes")
    other = MustShow(action="a chef folding dough")
    assert scene_vision.cache_key(str(clip), DOCTOR) != \
        scene_vision.cache_key(str(clip), other)


def test_the_prompt_version_participates_in_the_key(tmp_path, monkeypatch):
    """A verdict cached under an older prompt answered a different question."""
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"bytes")
    before = scene_vision.cache_key(str(clip), DOCTOR)
    monkeypatch.setattr(scene_vision, "PROMPT_VERSION", "99")
    assert scene_vision.cache_key(str(clip), DOCTOR) != before


def test_the_model_participates_in_the_key(tmp_path, monkeypatch):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"bytes")
    before = scene_vision.cache_key(str(clip), DOCTOR)
    monkeypatch.setenv("SCENE_VISION_MODEL", "some-other-model")
    assert scene_vision.cache_key(str(clip), DOCTOR) != before


def test_the_key_is_content_addressed_not_path_addressed(tmp_path):
    """The same asset reached through two providers is one question."""
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    a.write_bytes(b"identical")
    b.write_bytes(b"identical")
    assert scene_vision.cache_key(str(a), DOCTOR) == scene_vision.cache_key(str(b), DOCTOR)


def test_a_corrupt_cache_entry_is_re_inspected(tmp_path, monkeypatch, frames):
    _answer(monkeypatch)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"bytes")
    key = scene_vision.cache_key(str(clip), DOCTOR)
    with open(scene_vision._cache_path(str(tmp_path), key), "w") as handle:
        json.dump({"unexpected": "shape"}, handle)

    assert scene_vision.verify(str(clip), DOCTOR, str(tmp_path)).inspected is True


# --------------------------------------------------------------------------- #
# bounds
# --------------------------------------------------------------------------- #

def test_every_bound_has_a_ceiling(monkeypatch):
    """A verification pass that can run unbounded across a job queue is a bill,
    not a feature."""
    monkeypatch.setenv("SCENE_VISION_MAX_CANDIDATES", "9999")
    monkeypatch.setenv("SCENE_VISION_FRAMES", "9999")
    assert scene_vision.max_candidates() <= 8
    assert scene_vision.frame_count() <= 16


@pytest.mark.parametrize("value", ["", "nonsense", "0", "-4"])
def test_a_bad_bound_falls_back_to_the_default(monkeypatch, value):
    monkeypatch.setenv("SCENE_VISION_MAX_CANDIDATES", value)
    assert scene_vision.max_candidates() >= 1


def test_evidence_records_what_answered_it(tmp_path, monkeypatch, frames):
    """A verdict without its model and prompt version cannot be audited later."""
    _answer(monkeypatch)
    evidence = scene_vision.verify("c.mp4", DOCTOR, str(tmp_path)).as_evidence()
    assert evidence["promptVersion"] == scene_vision.PROMPT_VERSION
    assert evidence["model"] == scene_vision.model_name()
    assert "reason" in evidence


# --------------------------------------------------------------------------- #
# transient provider failures
# --------------------------------------------------------------------------- #

def test_a_503_is_retried(tmp_path, monkeypatch, frames):
    """Gemini returns 503 'high demand' often enough that a single attempt
    left most scenes uninspected - two sample runs verified 1 and then 3 of 5,
    the rest failing this way. A check that silently does not run is the
    failure this module exists to prevent."""
    monkeypatch.setattr(scene_vision.time, "sleep", lambda s: None)
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("503 UNAVAILABLE. high demand")
        return {"shows": True, "confidence": 0.9, "start": 2, "end": 6}

    monkeypatch.setattr(scene_vision, "_ask", flaky)
    verdict = scene_vision.verify("c.mp4", DOCTOR, str(tmp_path))
    assert verdict.inspected is True
    assert len(calls) == 3


def test_a_permanent_error_is_not_retried(tmp_path, monkeypatch, frames):
    """A 404 for an unknown model will fail identically three times."""
    monkeypatch.setattr(scene_vision.time, "sleep", lambda s: None)
    calls = []

    def broken(*a, **k):
        calls.append(1)
        raise RuntimeError("404 NOT_FOUND. model does not exist")

    monkeypatch.setattr(scene_vision, "_ask", broken)
    assert scene_vision.verify("c.mp4", DOCTOR, str(tmp_path)).inspected is False
    assert len(calls) == 1


def test_retries_are_bounded(tmp_path, monkeypatch, frames):
    monkeypatch.setattr(scene_vision.time, "sleep", lambda s: None)
    monkeypatch.setenv("SCENE_VISION_RETRIES", "9999")
    calls = []

    def always_down(*a, **k):
        calls.append(1)
        raise RuntimeError("503 UNAVAILABLE")

    monkeypatch.setattr(scene_vision, "_ask", always_down)
    scene_vision.verify("c.mp4", DOCTOR, str(tmp_path))
    assert len(calls) <= 5, f"a dead provider was asked {len(calls)} times"


@pytest.mark.parametrize("message,expected", [
    ("503 UNAVAILABLE", True),
    ("429 RESOURCE_EXHAUSTED", True),
    ("model is currently experiencing high demand", True),
    ("504 Gateway Timeout", True),
    ("404 NOT_FOUND", False),
    ("400 INVALID_ARGUMENT", False),
    ("permission denied", False),
])
def test_transient_classification(message, expected):
    assert scene_vision._is_transient(RuntimeError(message)) is expected
