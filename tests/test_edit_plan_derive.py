"""edit_plan.derive / rollback / diff: a scene fix changes that scene and nothing else.

FIRST-PARTY TEST (Pshots P0). docs/pshots/EDITPLAN_V1.md §6.

    EditPlan v1 -> replace 3:2 -> EditPlan v2 -> roll back -> EditPlan v3 (= v1's media)
"""

import copy
import hashlib

import pytest

import edit_plan
import pshots
from edit_plan import PlanBuildError, Replacement
from test_edit_plan_builder import build

FIXER = "user:9c0d0000-0000-4000-8000-00000000c003"
LATER = "2026-09-15T11:00:00Z"


def replacement(label, state="verified"):
    return Replacement(
        source_sha256=hashlib.sha256(f"replacement:{label}".encode()).hexdigest(),
        source_kind="video", in_us=0, fill="loop",
        provenance_sha256=hashlib.sha256(f"credit:{label}".encode()).hexdigest(),
        verification_state=state)


def fix(plan, scenes, label="new clip"):
    return edit_plan.derive(plan, {scene: replacement(f"{label}:{scene}") for scene in scenes},
                            actor=FIXER, at=LATER)


def test_replacing_one_scene_changes_exactly_that_scene():
    v1 = build()
    before = pshots.canonical_json(v1)
    v2 = fix(v1, ["3:2"])

    assert pshots.canonical_json(v1) == before, "derive must not mutate its input"
    assert pshots.validate_plan(v2).ok
    assert (v2["version"], v2["parent_version"], v2["rollback_of"]) == (2, 1, None)
    assert v2["created"] == {"actor": FIXER, "at": LATER, "reason": "scene_fix"}

    change = edit_plan.diff(v1, v2)
    assert change.changed_scenes == ("3:2",)
    assert not (change.added_scenes or change.removed_scenes or change.timeline_changed
                or change.audio_changed or change.captions_changed or change.overlay_changed
                or change.canvas_changed or change.profile_changed or change.media_identical)

    old = {shot["scene_id"]: shot for shot in v1["media"]["shots"]}
    new = {shot["scene_id"]: shot for shot in v2["media"]["shots"]}
    for identity in old:
        same_key = old[identity]["picture"]["conform_key"] == new[identity]["picture"]["conform_key"]
        assert same_key is (identity != "3:2")
        assert old[identity]["frames"] == new[identity]["frames"]
        assert old[identity]["picture"]["motion"] == new[identity]["picture"]["motion"]

    assert v2["product"]["scenes"]["3:2"] == {
        "provenance_sha256": replacement("new clip:3:2").provenance_sha256,
        "introduced_in": 2, "decision": "replaced", "verification_state": "verified"}
    for identity, entry in v1["product"]["scenes"].items():
        if identity != "3:2":
            assert v2["product"]["scenes"][identity] == entry
    assert pshots.media_sha256(v2) != pshots.media_sha256(v1)


def test_several_pending_fixes_become_one_version():
    v2 = fix(build(), ["5:2", "2:1"])
    assert v2["version"] == 2
    assert edit_plan.diff(build(), v2).changed_scenes == ("2:1", "5:2")


@pytest.mark.parametrize("replacements, code", [
    ({"3:2": replacement("x", state="uninspected")}, "candidate_not_verified"),
    ({"3:2": replacement("x", state="rejected")}, "candidate_not_verified"),
    ({"9:9": replacement("x")}, "no_such_scene"),
    ({}, "nothing_to_apply"),
])
def test_fixes_that_are_refused(replacements, code):
    with pytest.raises(PlanBuildError) as caught:
        edit_plan.derive(build(), replacements, actor=FIXER, at=LATER)
    assert caught.value.code == code


def test_replacing_a_scene_with_its_own_footage_is_refused():
    v1 = build()
    source = v1["media"]["shots"][0]["picture"]["source"]
    same = Replacement(source["sha256"], source["kind"], source["in_us"], source["fill"],
                       "a" * 64, "verified")
    with pytest.raises(PlanBuildError) as caught:
        edit_plan.derive(v1, {"1:1": same}, actor=FIXER, at=LATER)
    assert caught.value.code == "replacement_unchanged"


def test_an_invalid_parent_is_refused():
    broken = copy.deepcopy(build())
    broken["media"]["clock"]["frame_count"] = 770
    with pytest.raises(PlanBuildError) as caught:
        fix(broken, ["3:2"])
    assert caught.value.code == "parent_invalid"


def test_rollback_restores_the_earlier_media_exactly():
    v1 = build()
    v2 = fix(v1, ["3:2"])
    v3 = edit_plan.rollback(v2, v1, actor=FIXER, at=LATER)

    assert pshots.validate_plan(v3).ok
    assert (v3["version"], v3["parent_version"], v3["rollback_of"]) == (3, 2, 1)
    assert v3["created"]["reason"] == "rollback"
    assert pshots.media_sha256(v3) == pshots.media_sha256(v1)
    assert v3["product"] == v1["product"]
    assert edit_plan.diff(v1, v3).media_identical
    assert edit_plan.diff(v2, v3).changed_scenes == ("3:2",)

    with pytest.raises(PlanBuildError) as caught:
        edit_plan.rollback(v3, v1, actor=FIXER, at=LATER)
    assert caught.value.code == "already_current"
    with pytest.raises(PlanBuildError) as caught:
        edit_plan.rollback(v1, v2, actor=FIXER, at=LATER)
    assert caught.value.code == "target_not_earlier"

    other = copy.deepcopy(v1)
    other["export"]["asset_id"] = "4b1e2c3d-0000-4000-8000-00000000ffff"
    with pytest.raises(PlanBuildError) as caught:
        edit_plan.rollback(v2, other, actor=FIXER, at=LATER)
    assert caught.value.code == "export_mismatch"


def test_an_export_keeps_at_most_ten_versions():
    plan = build()
    for step in range(2, 11):
        plan = fix(plan, ["3:2"], label=f"take {step}")
        assert plan["version"] == step
    with pytest.raises(PlanBuildError) as caught:
        fix(plan, ["3:2"], label="take 11")
    assert caught.value.code == "version_limit"
    with pytest.raises(PlanBuildError) as caught:
        edit_plan.rollback(plan, build(), actor=FIXER, at=LATER)
    assert caught.value.code == "version_limit"


def test_diff_names_audio_caption_and_timeline_changes():
    v1 = build()
    remixed = copy.deepcopy(v1)
    remixed["media"]["audio"]["mix_sha256"] = "b" * 64
    recaptioned = copy.deepcopy(v1)
    recaptioned["media"]["captions"]["ass_sha256"] = "c" * 64
    retimed = copy.deepcopy(v1)
    retimed["media"]["shots"][0]["frames"] = [0, 101]

    assert edit_plan.diff(v1, remixed).audio_changed
    assert edit_plan.diff(v1, recaptioned).captions_changed
    assert edit_plan.diff(v1, retimed).timeline_changed
    assert edit_plan.diff(v1, copy.deepcopy(v1)).media_identical
