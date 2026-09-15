"""Determinism across every allowed frame rate, measured at three levels.

FIRST-PARTY TEST (Pshots P1). docs/pshots/ENGINE_V1.md §5.

For the same plan, the same inputs and the same toolchain, rendered twice into
different directories:

* logical   - RenderResult.deterministic(): frame counts, ranges, hashes, versions;
* media     - md5 over every decoded video frame and audio sample;
* bytes     - sha256 of the output file and of every conformed segment.

All three are asserted, so a pass here is evidence of byte determinism ON THIS
HOST AND TOOLCHAIN. Nothing here proves it across machines or ffmpeg builds.
"""

import pytest

import pshots
import pshots_media as M

RATES = sorted(pshots.ALLOWED_FRAME_RATES)


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    root = tmp_path_factory.mktemp("determinism-media")
    return {"pattern": M.pattern_clip(str(root / "pattern.mp4"), rate="25"),
            "red": M.colour_clip(str(root / "red.mp4"), "red", rate="60"),
            "still": M.still(str(root / "still.png"), "white"),
            "mix": M.mix(str(root / "mix.wav"), 92_000),
            "root": root}


@pytest.mark.parametrize("rate", RATES, ids=[f"{n}-{d}" for n, d in RATES])
def test_two_renders_are_identical_at_every_level(sources, tmp_path, rate):
    shots = [dict(beat=1, shot=1, samples=36_000, sha=M.sha256(sources["pattern"]), in_us=250_000),
             dict(beat=1, shot=2, samples=30_000, sha=M.sha256(sources["still"]), kind="image"),
             dict(beat=2, shot=1, samples=26_000, sha=M.sha256(sources["red"]))]
    plan = M.plan(shots, rate=rate, mix_sha=M.sha256(sources["mix"]))
    inputs = pshots.Inputs(artifacts={M.sha256(p): p for p in
                                      (sources["pattern"], sources["still"], sources["red"], sources["mix"])})

    first = pshots.render(plan, inputs, tmp_path / "first")
    second = pshots.render(plan, inputs, tmp_path / "second")

    for result in (first, second):
        assert result.verification.passed, result.verification.failed()
        assert result.frame_count == plan["media"]["clock"]["frame_count"]
        assert result.verification.check("output.cadence_exact").passed
        assert result.verification.check("output.timebase").passed

    assert first.deterministic() == second.deterministic()                    # logical
    assert M.decoded_digest(first.output_path) == M.decoded_digest(second.output_path)  # media
    assert first.output_sha256 == second.output_sha256                        # bytes
    assert [s.sha256 for s in first.segments] == [s.sha256 for s in second.segments]
