"""Failure safety: every failed render names a stable code, touches no source,
replaces no existing artifact and leaves nothing half-promoted.

FIRST-PARTY TEST (Pshots P1). docs/pshots/ENGINE_V1.md §4.

Faults are injected only through public hooks: a `Toolchain` pointing at a
misbehaving ffmpeg wrapper (it reads the documented PSHOTS_STAGE variable) and
the `Control.progress` callback.
"""

import copy
import os
import time

import pytest

import pshots
import pshots_media as M

SECOND = 48_000


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    root = tmp_path_factory.mktemp("failure-media")
    red = M.colour_clip(str(root / "red.mp4"), "red")
    green = M.colour_clip(str(root / "green.mp4"), "green")
    short = M.colour_clip(str(root / "short.mp4"), "blue", seconds=1)
    mix = M.mix(str(root / "mix.wav"), 2 * SECOND)
    shots = [dict(beat=1, shot=1, samples=SECOND, sha=M.sha256(red)),
             dict(beat=2, shot=1, samples=SECOND, sha=M.sha256(green))]
    plan = M.plan(shots, mix_sha=M.sha256(mix))
    inputs = pshots.Inputs(artifacts={M.sha256(p): p for p in (red, green, mix)})
    return {"root": root, "red": red, "green": green, "short": short, "mix": mix,
            "plan": plan, "inputs": inputs}


def _fails(code, *args, **kwargs):
    with pytest.raises(pshots.EngineError) as caught:
        pshots.render(*args, **kwargs)
    assert caught.value.code == code, caught.value
    assert caught.value.code in pshots.ERROR_CODES
    return caught.value


def _clean(out):
    """Nothing promoted, nothing temporary left behind."""
    if not os.path.isdir(out):
        return
    names = os.listdir(out)
    assert "render.mp4" not in names and "segments" not in names
    assert not [name for name in names if name.startswith(".pshots-")]


def _sources_untouched(setup, before):
    assert {p: M.snapshot(p) for p in before} == before


@pytest.fixture
def untouched(setup):
    before = {p: M.snapshot(p) for p in (setup["red"], setup["green"], setup["mix"])}
    yield before
    _sources_untouched(setup, before)


def test_an_invalid_frame_range_never_reaches_ffmpeg(setup, tmp_path, untouched):
    plan = copy.deepcopy(setup["plan"])
    plan["media"]["shots"][1]["frames"][0] += 1
    error = _fails("plan_invalid", plan, setup["inputs"], tmp_path / "out")
    assert "plan.range_gap" in {problem.code for problem in error.problems}
    assert not os.path.exists(tmp_path / "out")


def test_a_missing_input(setup, tmp_path, untouched):
    inputs = pshots.Inputs(artifacts={M.sha256(setup["red"]): setup["red"],
                                      M.sha256(setup["mix"]): setup["mix"]})
    _fails("input_missing", setup["plan"], inputs, tmp_path / "out")
    assert not os.path.exists(tmp_path / "out")


def test_a_corrupt_input(setup, tmp_path, untouched):
    corrupt = tmp_path / "corrupt.mp4"
    corrupt.write_bytes(os.urandom(4096))
    plan = copy.deepcopy(setup["plan"])
    shot = plan["media"]["shots"][0]
    shot["picture"]["source"]["sha256"] = M.sha256(corrupt)
    shot["picture"]["conform_key"] = pshots.conform_key(shot, plan["media"]["canvas"])
    plan["product"]["scenes"]["1:1"]["provenance_sha256"] = M.fake_hash("corrupt")
    inputs = pshots.Inputs(artifacts={**setup["inputs"].artifacts, M.sha256(corrupt): str(corrupt)})
    _fails("input_invalid", plan, inputs, tmp_path / "out")
    assert not os.path.exists(tmp_path / "out")

    bad_mix = tmp_path / "mix.wav"
    bad_mix.write_bytes(b"RIFF" + os.urandom(2000))
    plan = copy.deepcopy(setup["plan"])
    plan["media"]["audio"]["mix_sha256"] = M.sha256(bad_mix)
    inputs = pshots.Inputs(artifacts={**setup["inputs"].artifacts, M.sha256(bad_mix): str(bad_mix)})
    _fails("input_invalid", plan, inputs, tmp_path / "out2")


def test_supplied_content_that_is_not_what_the_plan_pinned(setup, tmp_path, untouched):
    swapped = dict(setup["inputs"].artifacts)
    swapped[M.sha256(setup["red"])] = setup["green"]
    _fails("input_changed", setup["plan"], pshots.Inputs(artifacts=swapped), tmp_path / "out")
    assert not os.path.exists(tmp_path / "out")


def test_a_source_too_short_under_fill_error(setup, tmp_path, untouched):
    plan = M.plan([dict(beat=1, shot=1, samples=2 * SECOND, sha=M.sha256(setup["short"]), fill="error")],
                  mix_sha=M.sha256(setup["mix"]))
    inputs = pshots.Inputs(artifacts={M.sha256(setup["short"]): setup["short"],
                                      M.sha256(setup["mix"]): setup["mix"]})
    _fails("input_invalid", plan, inputs, tmp_path / "out")
    _clean(tmp_path / "out")


def test_a_source_mutated_during_the_render_fails_it(setup, tmp_path):
    victim = tmp_path / "victim.mp4"
    victim.write_bytes(open(setup["red"], "rb").read())
    plan = copy.deepcopy(setup["plan"])
    mix = setup["mix"]
    inputs = pshots.Inputs(artifacts={M.sha256(str(victim)): str(victim),
                                      M.sha256(setup["green"]): setup["green"], M.sha256(mix): mix})

    def mutate(stage, done, total):
        if stage == "compose" and done == 0:
            with open(victim, "ab") as handle:
                handle.write(b"\0")

    error = _fails("input_changed", plan, inputs, tmp_path / "out", control=pshots.Control(progress=mutate))
    assert M.sha256(setup["red"])[:12] in error.detail
    _clean(tmp_path / "out")
    assert not os.path.exists(tmp_path / "out" / "result.json")


def test_a_touched_timestamp_alone_also_fails_it(setup, tmp_path):
    victim = tmp_path / "victim.mp4"
    victim.write_bytes(open(setup["red"], "rb").read())
    inputs = pshots.Inputs(artifacts={M.sha256(str(victim)): str(victim),
                                      M.sha256(setup["green"]): setup["green"],
                                      M.sha256(setup["mix"]): setup["mix"]})

    def touch(stage, done, total):
        if stage == "compose" and done == 0:
            os.utime(victim, ns=(time.time_ns(), time.time_ns() + 10_000_000_000))

    _fails("input_changed", setup["plan"], inputs, tmp_path / "out", control=pshots.Control(progress=touch))
    _clean(tmp_path / "out")


@pytest.mark.parametrize("stage", ["conform:", "compose"])
def test_a_failed_ffmpeg_step(setup, tmp_path, untouched, stage):
    tools = M.fault_toolchain(str(tmp_path), stage_prefix=stage, mode="fail")
    error = _fails("render_failed", setup["plan"], setup["inputs"], tmp_path / "out", toolchain=tools)
    assert "injected failure" in error.detail
    assert not error.retryable
    _clean(tmp_path / "out")
    assert not os.path.exists(tmp_path / "out" / "result.json")


def test_an_output_that_fails_validation_is_quarantined_not_promoted(setup, tmp_path, untouched):
    tools = M.fault_toolchain(str(tmp_path), stage_prefix="compose", mode="drop_frame")
    out = tmp_path / "out"
    error = _fails("validation_failed", setup["plan"], setup["inputs"], out, toolchain=tools)
    assert {"output.frame_count", "output.shot_ranges"} <= set(error.result.failed())
    assert sorted(os.listdir(out)) == ["render.rejected.mp4", "result.json"]
    _clean(out)


def test_an_existing_artifact_is_never_replaced(setup, tmp_path, untouched):
    out = tmp_path / "out"
    out.mkdir()
    (out / "render.mp4").write_bytes(b"the previous, valid render")
    (out / "notes.txt").write_text("unrelated")
    _fails("output_conflict", setup["plan"], setup["inputs"], out)
    assert (out / "render.mp4").read_bytes() == b"the previous, valid render"
    assert sorted(os.listdir(out)) == ["notes.txt", "render.mp4"]

    # A failing render next to unrelated files leaves them exactly as they were.
    other = tmp_path / "other"
    other.mkdir()
    (other / "notes.txt").write_text("unrelated")
    tools = M.fault_toolchain(str(tmp_path), stage_prefix="compose", mode="fail")
    _fails("render_failed", setup["plan"], setup["inputs"], other, toolchain=tools)
    assert sorted(os.listdir(other)) == ["notes.txt"]


def test_a_missing_toolchain_is_an_environment_error(setup, tmp_path):
    error = _fails("environment", setup["plan"], setup["inputs"], tmp_path / "out",
                   toolchain=pshots.Toolchain(ffmpeg="/nonexistent/ffmpeg"))
    assert error.retryable
    assert not os.path.exists(tmp_path / "out")


def test_cancellation_and_deadline(setup, tmp_path, untouched):
    state = {"stop": False}

    def progress(stage, done, total):
        if stage == "conform" and done == 1:
            state["stop"] = True

    _fails("cancelled", setup["plan"], setup["inputs"], tmp_path / "out",
           control=pshots.Control(progress=progress, cancelled=lambda: state["stop"]))
    _clean(tmp_path / "out")
    error = _fails("deadline_exceeded", setup["plan"], setup["inputs"], tmp_path / "late",
                   control=pshots.Control(deadline=time.monotonic() - 1))
    assert error.retryable


def test_an_unsupported_overlay_is_refused_up_front(setup, tmp_path):
    plan = copy.deepcopy(setup["plan"])
    plan["media"]["overlay"] = {"kind": "band", "spec_sha256": M.fake_hash("band")}
    _fails("render_failed", plan, setup["inputs"], tmp_path / "out")
    assert not os.path.exists(tmp_path / "out")
