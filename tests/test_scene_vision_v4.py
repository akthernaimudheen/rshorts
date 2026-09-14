"""Version-4 scene verification: deterministic server rules.

FIRST-PARTY TEST. No network: every answer below is a structured response of
the shape the version-4 schema produces, including answers where the model is
WRONG with high confidence. The rules under test are the server's, so they must
hold whatever the model claims.

Origin: a real search for "bacteria multiplying under a microscope" verified
a field of abstract purple particles (confidence 0.9) and a flat 2D cartoon of
petri dishes (confidence 1.0, described by the model itself as "Animation").
"""

import pytest

import scene_vision as sv

FRAMES = [(1.0, b"a"), (3.0, b"b"), (5.0, b"c")]

BACTERIA = sv.MustShow(
    subject="bacteria or other microorganisms", action="multiplying or dividing",
    setting="a microscopic view, as seen through a microscope",
    forbidden=("people using a microscope", "hand washing or soap",
               "laboratory equipment without a microscopic view"),
    mode="literal")
VENT = sv.MustShow(
    subject="a hydrothermal vent chimney (black smoker)", action="venting dark plumes of water",
    setting="the deep ocean floor",
    forbidden=("a volcano or steam vent on land", "scuba divers on a shallow reef",
               "a factory smokestack"), mode="literal")
EARTH = sv.MustShow(subject="planet Earth", setting="outer space",
                    relationship="Earth is the main subject, seen from space",
                    forbidden=("a globe or model of Earth",), mode="literal")


def answer(**overrides):
    """A v4 answer where every check passes - override what the clip gets wrong."""
    base = {"_schema": sv.SCHEMA_V4, "subject_seen": "the required subject",
            "media_type": "REAL_VIDEO", "subject_match": True, "action_match": True,
            "setting_match": True, "relationship_match": True, "prohibited_present": [],
            "evidence_tier": "DIRECT", "contradicts": False, "crop_safe": True,
            "confidence": 0.95, "start": 1.0, "end": 5.0, "detail": ""}
    base.update(overrides)
    return base


def judge(must_show, **overrides):
    return sv._judge(answer(**overrides), FRAMES, must_show)


# --------------------------------------------------------------------------- #
# bacteria multiplying under a microscope
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("media", ["ABSTRACT", "MOTION_GRAPHICS"])
def test_abstract_particles_are_rejected_even_when_the_model_says_they_match(media):
    v = judge(BACTERIA, media_type=media, confidence=1.0,
              subject_seen="purple glowing particles")
    assert v.state == sv.REJECTED and v.reason == sv.MEDIA_MISMATCH
    assert not v.usable()


@pytest.mark.parametrize("media", ["CARTOON", "ILLUSTRATION", "ANIMATION"])
def test_cartoons_illustrations_and_3d_animation_are_rejected_for_real_footage(media):
    v = judge(BACTERIA, media_type=media, confidence=1.0)
    assert v.state == sv.REJECTED and v.reason == sv.MEDIA_MISMATCH


def test_a_person_at_a_microscope_is_an_excluded_substitute():
    v = judge(BACTERIA, prohibited_present=["a person using a microscope"],
              subject_match=False)
    assert v.reason == sv.PROHIBITED_SUBSTITUTE


def test_real_microscopy_of_dividing_bacteria_passes():
    v = judge(BACTERIA, media_type="SCIENTIFIC_IMAGING")
    assert v.state == sv.VERIFIED and v.usable()
    assert v.media_type == "SCIENTIFIC_IMAGING" and v.evidence_tier == "DIRECT"


def test_bacteria_that_are_not_dividing_fail_on_the_action():
    v = judge(BACTERIA, media_type="SCIENTIFIC_IMAGING", action_match=False, confidence=1.0)
    assert v.reason == sv.ACTION_MISMATCH


# --------------------------------------------------------------------------- #
# hydrothermal vent
# --------------------------------------------------------------------------- #

def test_a_volcano_above_the_ocean_is_rejected():
    v = judge(VENT, contradicts=True, prohibited_present=["volcano on land"])
    assert v.state == sv.REJECTED
    assert v.reason in (sv.SEMANTIC_CONTRADICTION, sv.PROHIBITED_SUBSTITUTE)


def test_a_scuba_diver_on_a_reef_is_rejected():
    v = judge(VENT, prohibited_present=["scuba diver"], subject_match=False)
    assert v.reason == sv.PROHIBITED_SUBSTITUTE


def test_a_vent_in_the_wrong_setting_is_rejected():
    v = judge(VENT, setting_match=False, confidence=1.0)
    assert v.reason == sv.SETTING_MISMATCH


def test_an_underwater_black_smoker_passes():
    assert judge(VENT).state == sv.VERIFIED


# --------------------------------------------------------------------------- #
# Earth in deep space
# --------------------------------------------------------------------------- #

def test_earth_upstaged_by_another_planet_fails_the_relationship():
    v = judge(EARTH, relationship_match=False, confidence=0.9)
    assert v.reason == sv.RELATIONSHIP_MISMATCH


def test_earth_alone_in_space_passes():
    assert judge(EARTH).state == sv.VERIFIED


def test_a_desk_globe_is_an_excluded_substitute():
    assert judge(EARTH, prohibited_present=["globe"]).reason == sv.PROHIBITED_SUBSTITUTE


# --------------------------------------------------------------------------- #
# the rules themselves
# --------------------------------------------------------------------------- #

def test_confidence_never_overrides_a_hard_failure():
    for bad in ({"subject_match": False}, {"media_type": "CARTOON"},
                {"setting_match": False}, {"contradicts": True},
                {"evidence_tier": "METAPHORICAL"}):
        assert judge(BACTERIA, confidence=1.0, **bad).state == sv.REJECTED, bad


def test_a_missing_answer_counts_against_the_clip():
    raw = answer()
    del raw["subject_match"]
    assert sv._judge(raw, FRAMES, BACTERIA).reason == sv.CONTENT_MISMATCH
    raw = answer()
    del raw["media_type"]
    assert sv._judge(raw, FRAMES, BACTERIA).reason == sv.MEDIA_MISMATCH


def test_only_the_scenes_own_exclusions_can_prohibit():
    # The model listing something the scene never excluded is not a rejection.
    assert judge(EARTH, prohibited_present=["clouds"]).state == sv.VERIFIED


def test_literal_scenes_need_direct_evidence():
    assert judge(BACTERIA, media_type="SCIENTIFIC_IMAGING",
                 evidence_tier="CONTEXTUAL").reason == sv.EVIDENCE_TOO_WEAK


def test_unrequired_parts_do_not_fail():
    plants = sv.MustShow(subject="plants", action="withering", mode="literal")
    assert sv._judge(answer(setting_match=False, relationship_match=False),
                     FRAMES, plants).state == sv.VERIFIED


# --------------------------------------------------------------------------- #
# the scene decides what media are acceptable
# --------------------------------------------------------------------------- #

def test_a_conceptual_scene_accepts_an_explanatory_animation():
    process = sv.MustShow(subject="Earth's magnetic field", action="deflecting solar wind",
                          mode="conceptual")
    assert process.media_requirement() == sv.MEDIA_EXPLANATORY
    assert judge(process, media_type="ANIMATION", evidence_tier="CONCEPTUAL").state == sv.VERIFIED
    assert judge(process, media_type="ABSTRACT", evidence_tier="CONCEPTUAL").reason == sv.MEDIA_MISMATCH


def test_an_explicit_media_requirement_wins_over_the_mode():
    cartoon_ok = sv.MustShow(subject="a bacterium", mode="literal", media="explanatory")
    assert judge(cartoon_ok, media_type="CARTOON").state == sv.VERIFIED


def test_the_default_for_an_unstated_mode_is_real_footage():
    assert sv.MustShow(subject="x").media_requirement() == sv.MEDIA_REAL
    assert "Animation, cartoons" in sv.MustShow(subject="x").describe()


def test_the_media_requirement_is_part_of_the_cache_identity():
    real = sv.MustShow(subject="a bacterium")
    explanatory = sv.MustShow(subject="a bacterium", media="explanatory")
    assert real.identity() != explanatory.identity()


def test_verdicts_cached_under_the_old_prompt_are_not_reused(tmp_path, monkeypatch):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x" * 100)
    now = sv.cache_key(str(clip), BACTERIA, "ctx")
    monkeypatch.setattr(sv, "PROMPT_VERSION", "3")
    assert sv.cache_key(str(clip), BACTERIA, "ctx") != now


# --------------------------------------------------------------------------- #
# compatibility and the production entry point
# --------------------------------------------------------------------------- #

def test_answers_without_the_v4_marker_keep_the_old_rules():
    legacy = {"shows_subject": True, "setting_ok": True, "crop_safe": True,
              "confidence": 0.9, "start": 1.0, "end": 5.0}
    assert sv._judge(legacy, FRAMES, BACTERIA).state == sv.VERIFIED


def test_verify_applies_the_v4_rules(tmp_path, monkeypatch):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x" * 100)
    monkeypatch.setenv("SCENE_VISION_ENABLED", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(sv, "extract_frames", lambda path, times: FRAMES)
    monkeypatch.setattr(sv, "_ask", lambda *a, **k: answer(media_type="CARTOON", confidence=1.0))
    v = sv.verify(str(clip), BACTERIA, str(tmp_path / "cache"), duration=6.0)
    assert v.state == sv.REJECTED and v.reason == sv.MEDIA_MISMATCH and not v.cached
    again = sv.verify(str(clip), BACTERIA, str(tmp_path / "cache"), duration=6.0)
    assert again.cached and again.reason == sv.MEDIA_MISMATCH
