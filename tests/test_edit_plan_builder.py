"""edit_plan.build_initial: version 1 from what a finished render knew.

FIRST-PARTY TEST (Pshots P0). docs/pshots/EDITPLAN_V1.md §2-3.

Built from a synthetic payload in the exact shape `render_inputs.save` writes.
"""

import ast
import copy
import dataclasses
import hashlib
import json
import os
from fractions import Fraction

import pytest

import edit_plan
import pshots

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "edit_plan", "synthetic_export_8shots.json")
ASSET_ID = "4b1e2c3d-0000-4000-8000-00000000a001"
JOB_ID = "0b1f0000-0000-4000-8000-00000000b002"
ACTOR = "system:faceless_pipeline"
AT = "2026-09-15T10:02:11Z"

# Cumulative narration samples 0, 159360, 366720, 497280, 627840, 760320,
# 892800, 1062720, 1232640 -> interior cuts round half up, the end rounds up.
GOLDEN_CUTS = [0, 100, 229, 311, 392, 475, 558, 664, 771]


def fake_hash(label):
    return hashlib.sha256(f"synthetic:{label}".encode()).hexdigest()


def payload():
    with open(FIXTURE, encoding="utf-8") as handle:
        return json.load(handle)


def spec(data=None, **overrides):
    data = payload() if data is None else data
    arguments = dict(
        asset_id=ASSET_ID, job_id=JOB_ID,
        source_sha256={shot["path"]: fake_hash(shot["path"]) for shot in data["shots"]},
        mix_sha256=fake_hash("mix"), mix_channels=1,
        overlay={"kind": "band", "spec_sha256": fake_hash("overlay")},
        captions={"kind": "ass_burn", "ass_sha256": fake_hash("ass"),
                  "font_set_sha256": fake_hash("fonts")},
        caption_source="whisper", caption_timings_sha256=fake_hash("timings"),
        script_sha256=fake_hash("script"), audio_provenance_sha256=fake_hash("music"),
        actor=ACTOR, at=AT)
    arguments.update(overrides)
    return edit_plan.legacy_export_spec(data, **arguments)


def build(data=None, **overrides):
    return edit_plan.build_initial(spec(data, **overrides))


def test_version_one_is_valid_and_matches_the_payload():
    data = payload()
    plan = build(data)
    check = pshots.validate_plan(plan)
    assert check.ok, check.problems
    assert (plan["version"], plan["parent_version"], plan["rollback_of"]) == (1, None, None)
    assert plan["created"] == {"actor": ACTOR, "at": AT, "reason": "initial"}
    assert plan["export"] == {"asset_id": ASSET_ID, "job_id": JOB_ID}

    identities = [f"{s['provenance']['beat']}:{s['provenance']['shot']}" for s in data["shots"]]
    assert [shot["scene_id"] for shot in plan["media"]["shots"]] == identities


def test_cuts_come_from_cumulative_narration_samples():
    plan = build()
    shots = plan["media"]["shots"]
    cuts = [shots[0]["frames"][0]] + [shot["frames"][1] for shot in shots]
    assert cuts == GOLDEN_CUTS
    assert [shot["samples"][1] for shot in shots] == [
        159_360, 366_720, 497_280, 627_840, 760_320, 892_800, 1_062_720, 1_232_640]
    clock = plan["media"]["clock"]
    assert clock["total_samples"] == 1_232_640
    assert clock["frame_count"] == 771
    assert plan["media"]["audio"]["samples"] == 771 * 1600          # padded, never trimmed


def test_per_shot_rounding_would_have_drifted():
    seconds = [shot["seconds"] for shot in payload()["shots"]]
    per_shot = sum(pshots.round_half_up(Fraction(repr(value)) * 30) for value in seconds)
    assert per_shot == 772                                          # +53.3 ms past the narration
    assert build()["media"]["clock"]["frame_count"] == 771          # 25.68 s -> 770.4, rounded up


def test_sources_motion_and_product_references():
    plan = build()
    shots = plan["media"]["shots"]
    assert [shot["picture"]["source"]["kind"] for shot in shots] == [
        "video", "card", "video", "video", "video", "image", "video", "video"]
    assert shots[5]["picture"]["source"]["fill"] == "hold"
    assert shots[6]["picture"]["source"]["in_us"] == 1_840_000
    assert [shot["picture"]["motion"]["direction"] for shot in shots] == [
        "push_in", "pull_out"] * 4
    assert {shot["picture"]["motion"]["zoom_per_frame_ppm"] for shot in shots} == {800}

    scenes = plan["product"]["scenes"]
    assert scenes["2:1"]["verification_state"] == "uninspected"
    assert scenes["3:2"]["verification_state"] == "rejected"
    assert scenes["4:1"]["verification_state"] == "unknown"
    assert all(set(entry) == {"provenance_sha256", "introduced_in", "decision", "verification_state"}
               for entry in scenes.values())
    first = payload()["shots"][0]["provenance"]
    assert scenes["1:1"]["provenance_sha256"] == edit_plan.provenance_sha256(first)
    # References only: no provenance text travels inside the plan.
    encoded = pshots.canonical_json(plan).decode("utf-8")
    assert "example.invalid" not in encoded and "synthetic query" not in encoded


def test_short_shots_zoom_faster_as_the_renderer_does():
    data = payload()
    data["durations"][4] = 4.94
    data["shots"][6]["seconds"] = 2.40
    data["shots"][7]["seconds"] = 2.54
    shots = build(data)["media"]["shots"]
    assert shots[6]["picture"]["motion"]["zoom_per_frame_ppm"] == 1200
    assert shots[7]["picture"]["motion"]["zoom_per_frame_ppm"] == 800


def test_building_is_deterministic():
    first, second = build(), build(json.loads(json.dumps(payload(), sort_keys=True)))
    assert pshots.plan_sha256(first) == pshots.plan_sha256(second)
    assert pshots.canonical_json(first) == pshots.canonical_json(second)


@pytest.mark.parametrize("edit, code", [
    (lambda d: d["shots"][2].update(seconds=5.50), "shot_exceeds_beat"),
    (lambda d: d["shots"][3].update(seconds=3.72), "shot_split_mismatch"),
    (lambda d: d["durations"].append(2.0), "beat_mismatch"),
    (lambda d: d["shots"][0]["provenance"].update(verificationState="maybe"),
     "verification_state_unknown"),
    (lambda d: d["shots"].insert(0, d["shots"].pop(1)), "shot_order"),
])
def test_plans_that_must_not_be_made(edit, code):
    data = payload()
    edit(data)
    with pytest.raises(edit_plan.PlanBuildError) as caught:
        build(data)
    assert caught.value.code == code


def test_a_shot_that_rounds_to_nothing_is_refused():
    data = payload()
    data["shots"][2]["seconds"] = 0.005
    data["shots"][3]["seconds"] = 5.435
    with pytest.raises(edit_plan.PlanBuildError) as caught:
        build(data)
    assert caught.value.code == "shot_too_short"


def test_a_source_without_a_content_hash_is_refused():
    data = payload()
    hashes = {shot["path"]: fake_hash(shot["path"]) for shot in data["shots"][1:]}
    with pytest.raises(edit_plan.PlanBuildError) as caught:
        build(data, source_sha256=hashes)
    assert caught.value.code == "source_unknown"


def test_an_invalid_result_is_refused_not_returned():
    bad = dataclasses.replace(spec(), mix_sha256="not-a-hash")
    with pytest.raises(edit_plan.PlanBuildError) as caught:
        edit_plan.build_initial(bad)
    assert caught.value.code == "invalid_plan"
    assert "plan.hash_invalid" in {problem.code for problem in caught.value.problems}


def test_engine_flag_defaults_off(monkeypatch):
    monkeypatch.delenv("PSHOTS_ENGINE_ENABLED", raising=False)
    assert edit_plan.engine_enabled() is False
    for value, expected in (("true", True), ("1", True), ("on", True), ("false", False),
                            ("0", False), ("", False), ("enabled", False)):
        assert edit_plan.engine_enabled({"PSHOTS_ENGINE_ENABLED": value}) is expected
    with open(os.path.join(ROOT, ".env.example"), encoding="utf-8") as handle:
        assert "PSHOTS_ENGINE_ENABLED=false" in handle.read().splitlines()


# --------------------------------------------------------------------------- #
# the mirrored renderer facts must stay true
# --------------------------------------------------------------------------- #

def _source(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
        return handle.read()


def test_mirrored_constants_match_faceless_local():
    source = _source("faceless_local.py")
    tree = ast.parse(source)
    assigned = {}
    functions = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assigned[target.id] = node.value
                elif (isinstance(target, ast.Tuple)
                      and all(isinstance(element, ast.Name) for element in target.elts)):
                    try:
                        values = ast.literal_eval(node.value)
                    except ValueError:
                        continue
                    names = [element.id for element in target.elts]
                    assigned.update({n: ast.Constant(v) for n, v in zip(names, values)})
        elif isinstance(node, ast.FunctionDef):
            functions[node.name] = ast.get_source_segment(source, node)

    assert ast.literal_eval(assigned["FPS"]) == edit_plan.FACELESS_RATE.num
    assert edit_plan.FACELESS_RATE.den == 1
    assert (assigned["W"].value, assigned["H"].value) == (edit_plan.FACELESS_WIDTH,
                                                          edit_plan.FACELESS_HEIGHT)
    assert frozenset(ast.literal_eval(assigned["_STILL_SUFFIXES"])) == edit_plan.STILL_SUFFIXES

    segment = functions["_segment"]
    assert "0.0012 if seconds <= 2.5 else 0.0008" in segment
    assert "1.15" in segment
    assert "push_in=(i % 2 == 0)" in functions["assemble"]
    assert (edit_plan.FAST_ZOOM_PER_FRAME_PPM, edit_plan.SLOW_ZOOM_PER_FRAME_PPM,
            edit_plan.FAST_ZOOM_MAX_MS, edit_plan.ZOOM_LIMIT_PPM) == (1200, 800, 2500, 1_150_000)


def test_the_payload_shape_is_what_render_inputs_writes():
    source = _source("render_inputs.py")
    for key in ('"durations"', '"shots"', '"path"', '"seconds"', '"start"', '"provenance"'):
        assert key in source
    sample = copy.deepcopy(payload())
    assert set(sample) >= {"durations", "shots", "script"}
