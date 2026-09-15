"""pshots.verify: real files against their plan - dropped, duplicated and
mistimed frames fail; the NVENC-style join and a noisy avg_frame_rate do not.

FIRST-PARTY TEST (Pshots P1). docs/pshots/ENGINE_V1.md §3.
"""

import copy
import json
import os

import pytest

import pshots
import pshots_media as M

FIXTURES = os.path.join(M.ROOT, "tests", "fixtures", "pshots_cadence")


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    """394 frames with cuts at 100, 230 and 312 - the recorded NVENC fixture's shape."""
    root = tmp_path_factory.mktemp("verify-media")
    colours = ["red", "green", "blue", "yellow"]
    clips = [M.colour_clip(str(root / f"{name}.mp4"), name, seconds=5) for name in colours]
    boundaries = [0, 160_000, 368_000, 499_200, 630_400]
    shots = [dict(beat=index + 1, shot=1, samples=boundaries[index + 1] - boundaries[index],
                  sha=M.sha256(clip)) for index, clip in enumerate(clips)]
    mix = M.mix(str(root / "mix.wav"), 630_400)
    plan = M.plan(shots, mix_sha=M.sha256(mix))
    assert [shot["frames"] for shot in plan["media"]["shots"]] == [[0, 100], [100, 230], [230, 312], [312, 394]]
    inputs = pshots.Inputs(artifacts={M.sha256(p): p for p in clips + [mix]})
    result = pshots.render(plan, inputs, root / "out")
    segments = {s.scene_id: s.path for s in result.segments}
    return {"root": root, "plan": plan, "result": result, "segments": segments,
            "inputs": inputs, "clips": clips, "mix": mix}


def _variant(rendered, name, video_filter):
    return M.rewrite(rendered["result"].output_path, str(rendered["root"] / name), video_filter)


def test_the_render_itself_verifies(rendered):
    check = pshots.verify(rendered["plan"], rendered["result"].output_path,
                          segments=rendered["segments"], inputs=rendered["inputs"],
                          expected_output_sha256=rendered["result"].output_sha256)
    assert check.passed, check.failed()
    assert check.check("output.hash").passed
    assert check.check("inputs.unchanged").passed
    assert check.frame_count == 394 and check.max_deviation_ticks == 0


def test_a_dropped_frame_fails(rendered):
    path = _variant(rendered, "dropped.mp4", "select='not(eq(n,150))',settb=1/15360,setpts=N*512")
    check = pshots.verify(rendered["plan"], path, segments=rendered["segments"])
    assert not check.passed
    assert {"output.frame_count", "output.end", "output.shot_ranges"} <= set(check.failed())


def test_a_duplicated_frame_fails(rendered):
    path = _variant(rendered, "duplicated.mp4", "loop=loop=1:size=1:start=150,settb=1/15360,setpts=N*512")
    check = pshots.verify(rendered["plan"], path, segments=rendered["segments"])
    assert not check.passed
    assert {"output.frame_count", "output.end", "output.shot_ranges"} <= set(check.failed())


def test_wrong_cadence_fails_with_the_right_frame_count(rendered):
    path = _variant(rendered, "cadence.mp4", "settb=1/15360,setpts=N*614")    # ~25 fps timing
    check = pshots.verify(rendered["plan"], path, segments=rendered["segments"])
    assert check.check("output.frame_count").passed
    assert not check.check("output.cadence").passed
    assert not check.passed


def test_the_recorded_nvenc_join_passes(rendered):
    with open(os.path.join(FIXTURES, "nvenc_concat_copy_30fps.json"), encoding="utf-8") as handle:
        recorded = json.load(handle)
    path = _variant(rendered, "nvenc-join.mp4",
                    "settb=1/15360,setpts='N*512-5*(gte(N,100)+gte(N,230)+gte(N,312))'")
    probed = M.ffprobe_pts(path)
    assert probed == recorded["pts"], "the file reproduces the recorded NVENC timestamps"

    check = pshots.verify(rendered["plan"], path, segments=rendered["segments"])
    assert check.passed, check.failed()
    assert check.max_deviation_ticks == 15
    assert not check.check("output.cadence_exact").passed          # recorded as a warning
    assert check.check("output.cadence_exact").severity == "warning"
    assert check.diagnostics["reported_avg_frame_rate"] != "30/1"   # and it does not gate


def test_wrong_geometry_and_audio_are_caught(rendered):
    plan = copy.deepcopy(rendered["plan"])
    plan["media"]["canvas"]["width"] = 360
    for shot in plan["media"]["shots"]:
        shot["picture"]["conform_key"] = pshots.conform_key(shot, plan["media"]["canvas"])
    check = pshots.verify(plan, rendered["result"].output_path)
    assert not check.check("output.geometry").passed

    stereo = copy.deepcopy(rendered["plan"])
    stereo["media"]["audio"]["channels"] = 2
    check = pshots.verify(stereo, rendered["result"].output_path)
    assert not check.check("output.audio_stream").passed


def test_missing_output_hash_mismatch_and_changed_inputs(rendered, tmp_path):
    missing = pshots.verify(rendered["plan"], str(tmp_path / "nothing.mp4"))
    assert not missing.passed and missing.failed() == ("output.exists",)

    check = pshots.verify(rendered["plan"], rendered["result"].output_path,
                          expected_output_sha256="0" * 64)
    assert not check.check("output.hash").passed

    changed = tmp_path / "changed.mp4"
    changed.write_bytes(open(rendered["clips"][0], "rb").read() + b"\0")
    artifacts = dict(rendered["inputs"].artifacts)
    artifacts[M.sha256(rendered["clips"][0])] = str(changed)
    check = pshots.verify(rendered["plan"], rendered["result"].output_path,
                          inputs=pshots.Inputs(artifacts=artifacts))
    assert not check.check("inputs.unchanged").passed


def test_without_segments_ranges_are_reported_not_evaluated(rendered):
    check = pshots.verify(rendered["plan"], rendered["result"].output_path)
    ranges = check.check("output.shot_ranges")
    assert ranges.severity == "warning" and "not evaluated" in ranges.actual
    assert check.passed


def test_verify_refuses_an_invalid_plan(rendered):
    plan = copy.deepcopy(rendered["plan"])
    plan["media"]["clock"]["frame_count"] = 393
    with pytest.raises(pshots.EngineError) as caught:
        pshots.verify(plan, rendered["result"].output_path)
    assert caught.value.code == "plan_invalid"
