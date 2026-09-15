"""pshots.render: a valid EditPlan and its inputs in, a verified video out.

FIRST-PARTY TEST (Pshots P1). docs/pshots/ENGINE_V1.md.

Real media, generated at test time with lavfi. Only the public `pshots` API is
used; the engine's private modules are never touched.
"""

import json
import os

import pytest

import pshots
import pshots_media as M

SECOND = 48_000


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    root = tmp_path_factory.mktemp("render-media")
    sources = {
        "red": M.colour_clip(str(root / "red.mp4"), "red"),
        "green": M.colour_clip(str(root / "green.mp4"), "green"),
        "blue": M.colour_clip(str(root / "blue.mp4"), "blue"),
        "yellow": M.colour_clip(str(root / "yellow.mp4"), "yellow"),
        "pattern25": M.pattern_clip(str(root / "pattern25.mp4"), rate="25"),
        "pattern60": M.pattern_clip(str(root / "pattern60.mp4"), rate="60"),
        "still": M.still(str(root / "still.png"), "white"),
    }
    return root, sources


def _inputs(*paths, fonts=None):
    return pshots.Inputs(artifacts={M.sha256(p): p for p in paths},
                         font_sets={pshots.font_set_sha256(fonts): fonts} if fonts else {})


def _snapshots(paths):
    return {path: M.snapshot(path) for path in paths}


def test_multi_shot_render_is_verified_and_leaves_its_sources_alone(media, tmp_path):
    root, src = media
    shots = [dict(beat=1, shot=1, samples=SECOND, sha=M.sha256(src["pattern25"]), in_us=500_000),
             dict(beat=2, shot=1, samples=40_000, sha=M.sha256(src["pattern60"])),
             dict(beat=2, shot=2, samples=30_000, sha=M.sha256(src["still"]), kind="image"),
             dict(beat=3, shot=1, samples=45_000, sha=M.sha256(src["red"]))]
    mix = M.mix(str(tmp_path / "mix.wav"), sum(s["samples"] for s in shots))
    plan = M.plan(shots, mix_sha=M.sha256(mix))
    used = [src["pattern25"], src["pattern60"], src["still"], src["red"], mix]
    before = _snapshots(used)

    result = pshots.render(plan, _inputs(*used), tmp_path / "out")

    assert _snapshots(used) == before, "a source changed"
    assert result.verification.passed
    assert result.verification.failed() == ()
    assert result.frame_count == plan["media"]["clock"]["frame_count"] == 102   # 163000 samples -> 101.875 -> 102
    assert result.media_sha256 == pshots.media_sha256(plan)
    assert result.output_sha256 == M.sha256(result.output_path)
    assert all(info["unchanged"] for info in result.inputs.values())
    assert [s.scene_id for s in result.segments] == ["1:1", "2:1", "2:2", "3:1"]
    assert [s.frames for s in result.segments] == [tuple(shot["frames"]) for shot in plan["media"]["shots"]]
    for segment in result.segments:
        assert M.sha256(segment.path) == segment.sha256
    for name in ("output.decodes", "output.frame_count", "output.cadence", "output.geometry",
                 "output.timebase", "output.audio_duration", "output.shot_ranges",
                 "output.metadata", "inputs.unchanged"):
        assert result.verification.check(name).passed, name
    assert result.verification.max_deviation_ticks == 0

    out = tmp_path / "out"
    assert sorted(os.listdir(out)) == ["render.mp4", "result.json", "segments"]
    stored = json.loads((out / "result.json").read_text())
    assert stored["passed"] is True
    assert stored["deterministic"]["output_sha256"] == result.output_sha256


def test_single_shot_render(media, tmp_path):
    root, src = media
    mix = M.mix(str(tmp_path / "mix.wav"), 50_000)
    plan = M.plan([dict(beat=1, shot=1, samples=50_000, sha=M.sha256(src["blue"]))],
                  mix_sha=M.sha256(mix))
    result = pshots.render(plan, _inputs(src["blue"], mix), tmp_path / "out")
    assert result.verification.passed
    assert result.frame_count == 32                              # 50000 samples -> 31.25 -> 32
    assert {M.nearest(c, ["red", "green", "blue"]) for c in M.frame_colours(result.output_path)} == {"blue"}


def test_replacing_one_shot_changes_only_its_frames(media, tmp_path):
    root, src = media
    shots = [dict(beat=1, shot=1, samples=38_400, sha=M.sha256(src["red"])),
             dict(beat=2, shot=1, samples=38_400, sha=M.sha256(src["green"])),
             dict(beat=3, shot=1, samples=38_400, sha=M.sha256(src["blue"]))]
    mix = M.mix(str(tmp_path / "mix.wav"), 115_200)
    v1 = M.plan(shots, mix_sha=M.sha256(mix))
    v2 = M.replace_scene(v1, "2:1", M.sha256(src["yellow"]))
    inputs = _inputs(src["red"], src["green"], src["blue"], src["yellow"], mix)

    first = pshots.render(v1, inputs, tmp_path / "v1")
    second = pshots.render(v2, inputs, tmp_path / "v2")
    palette = ["red", "green", "blue", "yellow"]
    one = [M.nearest(c, palette) for c in M.frame_colours(first.output_path)]
    two = [M.nearest(c, palette) for c in M.frame_colours(second.output_path)]
    assert one == ["red"] * 24 + ["green"] * 24 + ["blue"] * 24
    assert two == ["red"] * 24 + ["yellow"] * 24 + ["blue"] * 24

    by_scene = lambda result: {s.scene_id: s.sha256 for s in result.segments}
    assert by_scene(first)["1:1"] == by_scene(second)["1:1"]
    assert by_scene(first)["3:1"] == by_scene(second)["3:1"]
    assert by_scene(first)["2:1"] != by_scene(second)["2:1"]

    # The v2 plan's ranges are checked against real pictures: the v1 video,
    # which still shows green in 2:1's frames, does not satisfy v2.
    wrong = pshots.verify(v2, first.output_path, segments={s.scene_id: s.path for s in second.segments})
    assert not wrong.passed
    assert not wrong.check("output.shot_ranges").passed
    right = pshots.verify(v2, second.output_path, segments={s.scene_id: s.path for s in second.segments})
    assert right.passed


def test_full_size_captioned_render(media, tmp_path):
    root, src = media
    fonts = M.font_set(str(tmp_path / "fonts"))
    captions = M.captions(str(tmp_path / "captions.ass"))
    shots = [dict(beat=1, shot=1, samples=38_400, sha=M.sha256(src["pattern25"]), in_us=1_000_000),
             dict(beat=1, shot=2, samples=38_400, sha=M.sha256(src["green"])),
             dict(beat=2, shot=1, samples=40_000, sha=M.sha256(src["still"]), kind="image")]
    mix = M.mix(str(tmp_path / "mix.wav"), 116_800)
    plan = M.plan(shots, width=1080, height=1920, mix_sha=M.sha256(mix),
                  caption=(M.sha256(captions), pshots.font_set_sha256(fonts)))
    used = [src["pattern25"], src["green"], src["still"], mix, captions]
    before = _snapshots(used + [os.path.join(fonts, "Anton-Regular.ttf")])

    result = pshots.render(plan, _inputs(*used, fonts=fonts), tmp_path / "out")
    assert result.verification.passed, result.verification.failed()
    assert result.frame_count == 73
    assert result.verification.check("output.geometry").actual == "1080x1920 SAR 1:1"
    assert _snapshots(used + [os.path.join(fonts, "Anton-Regular.ttf")]) == before

    # Burned captions are part of the determinism claim: same bytes again.
    again = pshots.render(plan, _inputs(*used, fonts=fonts), tmp_path / "again")
    assert again.deterministic() == result.deterministic()
    assert again.output_sha256 == result.output_sha256


def test_rendering_does_not_depend_on_where_the_output_goes(media, tmp_path):
    root, src = media
    mix = M.mix(str(tmp_path / "mix.wav"), 40_000)
    plan = M.plan([dict(beat=1, shot=1, samples=40_000, sha=M.sha256(src["pattern60"]))],
                  mix_sha=M.sha256(mix))
    inputs = _inputs(src["pattern60"], mix)
    near = pshots.render(plan, inputs, tmp_path / "a")
    far = pshots.render(plan, inputs, tmp_path / "deeper" / "and a space" / "b")
    assert near.deterministic() == far.deterministic()
