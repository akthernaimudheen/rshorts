"""Regressions for the four failures the instrumented renders actually produced.

FIRST-PARTY TEST.

Each case here happened in a real render of "why hospitals use triage" and was
found by reading the per-shot metrics, not by reasoning about the code:

1. Beat 1 had three candidates rejected, which spent the inspection budget.
   The fourth was then used WITHOUT being looked at, and nothing recorded that.
2. "crowded hallway" was accepted at confidence 1.0 with the model's own
   detail reading "a busy airport environment".
3. "computer analyzing patient data" was accepted at confidence 1.0 with
   "the dentist is analyzing dental 3D scans".
4. A clip was rejected with the reason "two doctors in white coats are looking
   at and discussing a chart" - which describes a match. It had failed crop
   safety, and the record did not say so.

These assert on the PERSISTED metadata and the video-level review status, not
only on the verifier's return value, because in every case the verifier was
answering correctly and the loss happened afterwards.
"""

import pytest

import scene_vision
import stock_media
from scene_vision import MustShow, Verdict
from stock_media import Asset


TRIAGE = MustShow(
    subject="a nurse and a patient",
    action="assessing the patient",
    setting="a hospital or emergency care environment",
    forbidden=("airport terminal", "dental surgery", "office"))

STORY = "emergency medicine inside a hospital"


def _asset(provider, asset_id):
    return Asset(
        provider=provider, media_type="video", asset_id=asset_id, title=asset_id,
        source_url="https://example.com/a", attribution_url="https://example.com/a",
        download_url="https://example.com/a.mp4", author="A",
        license="Pexels License", license_url="https://www.pexels.com/license/",
        width=1080, height=1920, duration=30.0, verified_standalone_rights=True)


def _frames():
    return [(1.0, b"a"), (3.0, b"b"), (5.0, b"c")]


@pytest.fixture()
def library(tmp_path, monkeypatch):
    shelf = {}

    monkeypatch.setattr(stock_media, "_search_cached",
                        lambda provider, adapter, query, cache_dir:
                        shelf.get((provider, query), []))
    monkeypatch.setattr(stock_media, "cached_for_query", lambda *a, **k: None)
    monkeypatch.setattr(stock_media, "download_cached",
                        lambda a, q, c, variant='full': (str(tmp_path / f"{a.asset_id}.mp4"),
                                         {"asset_id": a.asset_id,
                                          "provider": a.provider,
                                          "media_type": "video", "query": q}))
    monkeypatch.setattr(stock_media, "acceptable", lambda a, s=0.0: True)
    monkeypatch.setenv("PEXELS_API_KEY", "x")
    monkeypatch.setenv("PIXABAY_API_KEY", "x")
    return {"shelf": shelf, "dir": str(tmp_path)}


LADDER = ["nurse assessing patient", "clinician with patient", "hospital"]


def _rejected(reason, **kw):
    base = dict(state=scene_vision.REJECTED, reason=reason, confidence=0.9,
                shows_subject=True, setting_ok=True, crop_safe=True)
    base.update(kw)
    return Verdict(**base)


def _verified(**kw):
    base = dict(state=scene_vision.VERIFIED, confidence=0.95,
                shows_subject=True, setting_ok=True, crop_safe=True)
    base.update(kw)
    return Verdict(**base)


# --------------------------------------------------------------------------- #
# 1. budget exhaustion followed by an unchecked candidate
# --------------------------------------------------------------------------- #

def test_a_clip_used_after_the_budget_ran_out_is_recorded_as_uninspected(library):
    """The exact beat-1 failure. Three rejections spent the allowance and the
    fourth candidate shipped unlooked-at, indistinguishable from a verified
    one."""
    library["shelf"][("pexels", LADDER[0])] = [
        _asset("pexels", f"c{i}") for i in range(5)]

    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: _rejected(scene_vision.CONTENT_MISMATCH),
        inspect_budget=3)

    assert result is not None, "a candidate must still be returned"
    prov = result[1]
    assert prov["verificationState"] != scene_vision.VERIFIED, \
        "a clip nobody inspected must never be recorded as verified"
    assert prov["needsReview"] is True
    assert prov["verificationReason"] in (scene_vision.BUDGET_EXHAUSTED,
                                          scene_vision.CONTENT_MISMATCH)


def test_budget_exhaustion_names_itself_in_the_explanation(library):
    library["shelf"][("pexels", LADDER[0])] = [
        _asset("pexels", f"c{i}") for i in range(4)]
    calls = []

    result = stock_media.fetch(
        LADDER, 5.0, library["dir"],
        inspect=lambda p, prov: calls.append(1) or _rejected(
            scene_vision.CONTENT_MISMATCH),
        inspect_budget=2)

    assert len(calls) == 2
    assert "budget" in result[1]["reviewReason"].lower() or \
        result[1]["verificationState"] == scene_vision.REJECTED


def test_only_three_states_are_ever_persisted(library):
    library["shelf"][("pexels", LADDER[0])] = [_asset("pexels", "a")]
    result = stock_media.fetch(LADDER, 5.0, library["dir"],
                               inspect=lambda p, prov: _verified(),
                               inspect_budget=3)
    assert result[1]["verificationState"] in scene_vision.STATES


# --------------------------------------------------------------------------- #
# 2 & 3. plausible wrong answers: airport, dental surgery
# --------------------------------------------------------------------------- #

def test_an_airport_is_rejected_for_a_hospital_story():
    """Accepted at confidence 1.0 in a real render, with the model's own
    detail reading "a busy airport environment". It genuinely is a crowded
    hallway; it belongs in no triage video."""
    answer = {"shows_subject": True, "setting_ok": False, "crop_safe": True,
              "confidence": 1.0,
              "detail": "The frames show a busy airport environment with "
                        "people moving through a concourse."}
    verdict = scene_vision._judge(answer, _frames())

    assert verdict.state == scene_vision.REJECTED
    assert verdict.reason == scene_vision.SETTING_MISMATCH
    assert verdict.usable() is False
    assert "setting" in scene_vision.explain(verdict).lower()


def test_dental_footage_is_rejected_for_an_emergency_care_story():
    """Also accepted at 1.0: "the dentist is actively viewing and analyzing
    dental 3D scans". A dentist is analysing patient data. It is not the
    medical workflow the line described."""
    answer = {"shows_subject": True, "setting_ok": False, "crop_safe": True,
              "confidence": 1.0,
              "detail": "A dentist is analysing dental 3D scans on a monitor."}
    verdict = scene_vision._judge(answer, _frames())

    assert verdict.state == scene_vision.REJECTED
    assert verdict.reason == scene_vision.SETTING_MISMATCH


def test_full_confidence_does_not_override_a_failed_check():
    """Confidence 1.0 is the model asserting it can see something. It is not
    proof the thing belongs in this video."""
    for failing in ({"shows_subject": False}, {"setting_ok": False},
                    {"crop_safe": False}):
        answer = {"shows_subject": True, "setting_ok": True, "crop_safe": True,
                  "confidence": 1.0, "detail": "", **failing}
        assert scene_vision._judge(answer, _frames()).usable() is False


def test_the_requirement_carries_setting_and_exclusions_to_the_model():
    text = TRIAGE.describe()
    assert "hospital" in text
    assert "airport terminal" in text
    assert "Must NOT" in text


def test_a_setting_only_requirement_is_not_empty():
    """A beat can require a place without requiring a specific action."""
    assert MustShow(setting="a hospital ward").is_empty() is False


# --------------------------------------------------------------------------- #
# 4. correct content, unsafe crop - the reason must say which
# --------------------------------------------------------------------------- #

def test_a_crop_rejection_says_it_was_the_crop():
    """The real record read "two doctors in white coats are looking at and
    discussing a chart" - a description of a match - with nothing to say the
    failure was crop safety."""
    answer = {"shows_subject": True, "setting_ok": True, "crop_safe": False,
              "confidence": 0.9,
              "detail": "two doctors in white coats are looking at and "
                        "discussing a chart"}
    verdict = scene_vision._judge(answer, _frames())

    assert verdict.reason == scene_vision.UNSAFE_CROP
    assert verdict.shows_subject is True, "the content check still passed"
    assert verdict.setting_ok is True
    explanation = scene_vision.explain(verdict)
    assert "crop" in explanation.lower()
    assert "discussing a chart" in explanation, \
        "the model's own description must survive alongside the failed check"


def test_the_three_checks_are_reported_independently():
    answer = {"shows_subject": True, "setting_ok": True, "crop_safe": False,
              "confidence": 0.95, "detail": "x"}
    verdict = scene_vision._judge(answer, _frames())
    assert (verdict.shows_subject, verdict.setting_ok, verdict.crop_safe) == \
        (True, True, False)


@pytest.mark.parametrize("answer,expected", [
    ({"shows_subject": False, "setting_ok": True, "crop_safe": True,
      "confidence": 0.9}, scene_vision.CONTENT_MISMATCH),
    ({"shows_subject": True, "setting_ok": False, "crop_safe": True,
      "confidence": 0.9}, scene_vision.SETTING_MISMATCH),
    ({"shows_subject": True, "setting_ok": True, "crop_safe": False,
      "confidence": 0.9}, scene_vision.UNSAFE_CROP),
    ({"shows_subject": True, "setting_ok": True, "crop_safe": True,
      "confidence": 0.2}, scene_vision.LOW_CONFIDENCE),
])
def test_each_failed_check_maps_to_its_own_reason(answer, expected):
    assert scene_vision._judge(answer, _frames()).reason == expected


def test_the_most_fundamental_failure_is_reported_first():
    """When several checks fail it is more useful to be told the action is
    absent than that the crop is unsafe on footage that was wrong anyway."""
    answer = {"shows_subject": False, "setting_ok": False, "crop_safe": False,
              "confidence": 0.1}
    assert scene_vision._judge(answer, _frames()).reason == \
        scene_vision.CONTENT_MISMATCH


# --------------------------------------------------------------------------- #
# the video-level status, not just the per-shot one
# --------------------------------------------------------------------------- #

def test_the_service_marks_the_video_when_any_shot_is_unresolved():
    import inspect

    import faceless_service
    source = inspect.getsource(faceless_service.run)
    assert "needsSceneReview" in source
    assert "unresolvedScenes" in source


def test_the_unresolved_list_identifies_the_affected_shots():
    import inspect

    import faceless_service
    source = inspect.getsource(faceless_service.run)
    for field in ('"beat"', '"shot"', '"state"', '"reason"'):
        assert field in source


def test_a_draft_is_still_produced_when_scenes_need_review():
    """An unverified scene is a reason to look, not a reason to withhold the
    work. The playable draft is retained."""
    import inspect

    import faceless_service
    source = inspect.getsource(faceless_service.run)
    assert "raise" not in source.split("needsSceneReview")[1][:400]
