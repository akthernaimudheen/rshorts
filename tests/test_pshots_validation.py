"""validate_plan: every rule of schema v1, each failure named, never a raise.

FIRST-PARTY TEST (Pshots P0). docs/pshots/EDITPLAN_V1.md §4.
"""

import copy

import pytest

import pshots
from pshots_factory import hexid, mutated, rekey, valid_plan

SEEN_CODES = set()


def codes(plan) -> set:
    check = pshots.validate_plan(plan)
    found = {problem.code for problem in check.problems}
    SEEN_CODES.update(found)
    assert check.ok is (not found)
    if found:
        assert check.media_sha256 is None and check.frame_count is None
    return found


def test_the_factory_plan_is_valid():
    check = pshots.validate_plan(valid_plan())
    assert check.ok, check.problems
    assert check.frame_count == 393
    assert check.media_sha256 == pshots.media_sha256(valid_plan())


@pytest.mark.parametrize("value", [
    None, [], "plan", 3, {"schema": 1}, {"a": [[[[[1.5]]]]]}, {1: 2},
    {"schema": "ptshort.editplan", "schema_version": 1, "media": {"shots": "no"}},
    {"schema": "ptshort.editplan", "schema_version": 1, "media": {"shots": [None, 3, {}]},
     "product": {"scenes": []}},
])
def test_never_raises_on_anything(value):
    check = pshots.validate_plan(value)
    assert not check.ok and check.problems


def test_deep_nesting_is_a_problem_not_a_crash():
    value = 0
    for _ in range(50_000):
        value = [value]
    check = pshots.validate_plan({"schema": value})
    assert not check.ok


def test_structure():
    assert "plan.unknown_field" in codes(mutated(lambda p: p["media"].update(extra=1)))
    assert "plan.missing_field" in codes(mutated(lambda p: p["media"]["clock"].pop("rounding")))
    assert "plan.float_forbidden" in codes(mutated(
        lambda p: p["media"]["clock"].update(total_samples=627840.0)))
    assert "plan.wrong_type" in codes(mutated(lambda p: p.update(version=True)))
    assert "plan.not_object" in codes([])


def test_a_newer_schema_is_not_read_at_all():
    found = codes(mutated(lambda p: p.update(schema_version=2)))
    assert found == {"plan.schema_unsupported"}
    assert codes(mutated(lambda p: p.update(schema="other"))) == {"plan.schema_unsupported"}


def test_lineage():
    assert "plan.parent_invalid" in codes(mutated(lambda p: p.update(parent_version=1)))
    assert "plan.parent_invalid" in codes(mutated(lambda p: p.update(version=2)))
    assert "plan.created_invalid" in codes(mutated(
        lambda p: p.update(version=2, parent_version=1)))            # still "initial"
    assert "plan.parent_invalid" in codes(mutated(lambda p: p.update(rollback_of=1)))
    assert "plan.version_invalid" in codes(mutated(lambda p: p.update(version=0)))

    def rollback_without_target(p):
        p.update(version=3, parent_version=2)
        p["created"]["reason"] = "rollback"
    assert "plan.parent_invalid" in codes(mutated(rollback_without_target))

    def good_rollback(p):
        p.update(version=3, parent_version=2, rollback_of=1)
        p["created"]["reason"] = "rollback"
    assert codes(mutated(good_rollback)) == set()

    assert "plan.created_invalid" in codes(mutated(
        lambda p: p["created"].update(actor="someone")))
    assert "plan.created_invalid" in codes(mutated(
        lambda p: p["created"].update(at="2026-09-15 10:02")))
    assert "plan.id_invalid" in codes(mutated(
        lambda p: p["export"].update(asset_id="4B1E2C3D-0000-4000-8000-00000000A001")))


def test_canvas_and_rates():
    assert "plan.frame_rate_unsupported" in codes(mutated(
        lambda p: p["media"]["canvas"].update(fps={"num": 31, "den": 1})))
    assert "plan.sample_rate_unsupported" in codes(mutated(
        lambda p: p["media"]["clock"].update(sample_rate=44_100)))
    assert "plan.canvas_invalid" in codes(mutated(
        lambda p: p["media"]["canvas"].update(width=1081)))
    assert "plan.canvas_invalid" in codes(mutated(
        lambda p: p["media"]["canvas"].update(pix_fmt="yuv444p")))


def test_clock():
    assert "plan.frame_count_mismatch" in codes(mutated(
        lambda p: p["media"]["clock"].update(frame_count=392)))
    assert "plan.clock_invalid" in codes(mutated(
        lambda p: p["media"]["clock"].update(rounding="per_shot")))

    def too_long(p):
        total = 181 * 48_000
        p["media"]["clock"].update(total_samples=total, frame_count=5430)
    assert "plan.too_long" in codes(mutated(too_long))


def test_ranges():
    def gap(p):
        p["media"]["shots"][1]["frames"][0] = 101
    def overlap(p):
        p["media"]["shots"][1]["frames"][0] = 99
    def empty(p):
        p["media"]["shots"][1]["frames"] = [100, 100]
    def short_end(p):
        p["media"]["shots"][3]["frames"][1] = 392
    assert "plan.range_gap" in codes(mutated(gap))
    assert "plan.range_overlap" in codes(mutated(overlap))
    assert "plan.range_empty" in codes(mutated(empty))
    found = codes(mutated(short_end))
    assert {"plan.range_out_of_bounds", "plan.cut_mismatch"} <= found


def test_frames_must_be_the_cuts_their_samples_imply():
    def moved_cut(p):
        p["media"]["shots"][0]["frames"][1] = 101
        p["media"]["shots"][1]["frames"][0] = 101
        rekey(p)
    assert "plan.cut_mismatch" in codes(mutated(moved_cut))

    def per_shot_rounding(p):
        # The legacy lengths [100, 130, 82, 82] on the same samples.
        cuts = [0, 100, 230, 312, 394]
        for index, shot in enumerate(p["media"]["shots"]):
            shot["frames"] = [cuts[index], cuts[index + 1]]
        rekey(p)
    assert "plan.cut_mismatch" in codes(mutated(per_shot_rounding))

    def broken_samples(p):
        p["media"]["shots"][2]["samples"][0] = 366_721
    assert "plan.samples_invalid" in codes(mutated(broken_samples))
    assert "plan.samples_invalid" in codes(mutated(
        lambda p: p["media"]["shots"][3]["samples"].__setitem__(1, 627_000)))


def test_scene_identity_and_order():
    assert "plan.scene_id_invalid" in codes(mutated(
        lambda p: p["media"]["shots"][1].update(scene_id="2:2")))
    assert "plan.scene_id_invalid" in codes(mutated(
        lambda p: p["media"]["shots"][1].update(scene_id="02:1")))

    def duplicate(p):
        p["media"]["shots"][3].update(scene_id="3:1", shot=1)
    assert {"plan.scene_id_duplicate", "plan.scene_order_invalid"} <= codes(mutated(duplicate))

    def swapped(p):
        shots = p["media"]["shots"]
        shots[0], shots[1] = shots[1], shots[0]
    assert "plan.scene_order_invalid" in codes(mutated(swapped))

    def skipped_beat(p):
        p["media"]["shots"][1].update(beat=5, scene_id="5:1")
    assert "plan.scene_order_invalid" in codes(mutated(skipped_beat))


def test_shot_count_limits():
    assert "plan.shots_empty" in codes(mutated(lambda p: p["media"].update(shots=[])))

    def sixty_five(p):
        p["media"]["shots"] = p["media"]["shots"] * 17
    assert "plan.too_many_shots" in codes(mutated(sixty_five))


def test_pictures():
    assert "plan.conform_key_mismatch" in codes(mutated(
        lambda p: p["media"]["shots"][0]["picture"]["motion"].update(direction="pull_out")))
    assert "plan.conform_key_mismatch" in codes(mutated(
        lambda p: p["media"]["shots"][0]["picture"].update(conform_key=hexid("stale"))))
    assert "plan.hash_invalid" in codes(mutated(
        lambda p: p["media"]["shots"][0]["picture"]["source"].update(sha256="ABC")))
    assert "plan.source_invalid" in codes(mutated(
        lambda p: p["media"]["shots"][0]["picture"]["source"].update(kind="image")))
    assert "plan.source_invalid" in codes(mutated(
        lambda p: p["media"]["shots"][0]["picture"]["source"].update(in_us=-1)))
    assert "plan.motion_invalid" in codes(mutated(
        lambda p: p["media"]["shots"][0]["picture"]["motion"].update(zoom_limit_ppm=900_000)))
    assert "plan.conform_version_unsupported" in codes(mutated(
        lambda p: p["media"]["shots"][0]["picture"].update(conform_version=2)))

    def still_image(p):
        p["media"]["shots"][0]["picture"]["source"].update(kind="image", fill="hold")
        rekey(p)
    assert codes(mutated(still_image)) == set()


def test_audio_captions_overlay_profile():
    assert "plan.audio_mismatch" in codes(mutated(
        lambda p: p["media"]["audio"].update(samples=627_840)))       # the narration, unpadded
    assert "plan.audio_mismatch" in codes(mutated(
        lambda p: p["media"]["audio"].update(channels=6)))
    assert "plan.overlay_invalid" in codes(mutated(
        lambda p: p["media"].update(overlay={"kind": "banner"})))
    assert "plan.unknown_field" in codes(mutated(
        lambda p: p["media"].update(overlay={"kind": "none", "spec_sha256": hexid("x")})))
    assert "plan.captions_invalid" in codes(mutated(
        lambda p: p["media"].update(captions={"kind": "srt"})))
    assert "plan.profile_unsupported" in codes(mutated(
        lambda p: p["media"]["profile"].update(name="ptshort_vertical_hevc")))


def test_product_references():
    assert "plan.product_mismatch" in codes(mutated(
        lambda p: p["product"]["scenes"].pop("3:2")))
    assert "plan.product_mismatch" in codes(mutated(
        lambda p: p["product"]["scenes"].update({"9:1": copy.deepcopy(p["product"]["scenes"]["1:1"])})))
    assert "plan.product_mismatch" in codes(mutated(
        lambda p: p["product"]["scenes"]["2:1"].update(introduced_in=2)))
    assert "plan.product_mismatch" in codes(mutated(
        lambda p: p["product"]["scenes"]["2:1"].update(decision="replaced",
                                                        verification_state="uninspected")))
    assert "plan.enum_invalid" in codes(mutated(
        lambda p: p["product"]["scenes"]["2:1"].update(verification_state="VERIFIED")))
    assert "plan.product_mismatch" in codes(mutated(
        lambda p: p["product"]["captions"].update(timings_sha256=None)))

    def no_captions(p):
        p["media"]["captions"] = {"kind": "none"}
        p["product"]["captions"] = {"timings_sha256": None, "source": "none", "introduced_in": 1}
    assert codes(mutated(no_captions)) == set()


def test_every_reported_code_is_documented():
    # Self-contained: a broad sample of broken plans, independent of test order.
    samples = [None, {"schema": 1}, {"a": 1.5}]
    edits = [
        lambda p: p.update(version=0),
        lambda p: p.update(parent_version=1),
        lambda p: p["export"].update(asset_id="x"),
        lambda p: p["created"].update(actor="x"),
        lambda p: p["media"]["canvas"].update(width=7, fps={"num": 31, "den": 1}),
        lambda p: p["media"]["clock"].update(sample_rate=1, frame_count=1, range="x"),
        lambda p: p["media"]["shots"][1].update(scene_id="9:9", beat=4, samples=[1, 1], frames=[5, 5]),
        lambda p: p["media"]["shots"][0]["picture"]["source"].update(kind="x", sha256="x"),
        lambda p: p["media"]["shots"][0]["picture"].update(conform_version=9),
        lambda p: p["media"]["shots"][2]["picture"]["motion"].update(kind="x"),
        lambda p: p["media"].update(overlay={"kind": "x"}, captions={"kind": "x"}),
        lambda p: p["media"]["audio"].update(samples=1),
        lambda p: p["media"]["profile"].update(version=9),
        lambda p: p["product"]["scenes"]["1:1"].update(decision="x", introduced_in=9),
        lambda p: p["media"].update(shots=[]),
    ]
    samples.extend(mutated(edit) for edit in edits)
    reported = set()
    for sample in samples:
        reported |= {problem.code for problem in pshots.validate_plan(sample).problems}
    reported |= SEEN_CODES
    assert len(reported) >= 20
    assert reported <= pshots.PROBLEM_CODES
    assert all(code.startswith("plan.") for code in pshots.PROBLEM_CODES)


def test_a_validator_bug_is_a_problem_not_an_acceptance(monkeypatch):
    from pshots import validation

    def broken(self, value):
        raise RuntimeError("boom")
    monkeypatch.setattr(validation._Checker, "media", broken)
    check = pshots.validate_plan(valid_plan())
    assert not check.ok
    assert check.codes() == {"plan.validator_error"}
