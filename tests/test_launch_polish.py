"""First-user polish: honest beta messaging, black shots, AI image framing and
variety, and a faster assembly.

FIRST-PARTY TEST.

* A delivered beta video says what its scenes are made of, as counts.
* An unchecked stock clip that opens on black starts where the picture does;
  one that is black throughout is skipped.
* A generated square image keeps its whole picture in a vertical frame, shots
  of one beat ask for different views, and a near-copy is regenerated once.
* Shot segments are encoded two at a time, and a failed one is rebuilt alone.
"""

import io
import os
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from PIL import Image

import export_gate
import faceless_local
import scene_vision
import stock_media
import visual_fallback
from stock_media import Asset


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True, timeout=120)


def ffprobe_size(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height", "-of", "csv=p=0", path],
                         capture_output=True, text=True, check=True).stdout.strip()
    return tuple(int(v) for v in out.split(","))


# --------------------------------------------------------------------------- #
# step 2: what a beta video is made of
# --------------------------------------------------------------------------- #

def test_the_visual_summary_counts_each_kind_of_scene():
    meta = {"attribution": [
        {"provider": "pexels", "media_type": "video", "verificationStatus": "fallback_unverified"},
        {"provider": "pixabay", "media_type": "video", "verificationStatus": "verified"},
        {"provider": "cloudflare", "media_type": "generated", "provenance_state": "AI_UNVERIFIED"},
        {"provider": "rshorts-generated", "media_type": "generated"},
        "not an entry",
    ]}
    assert export_gate.visual_summary(meta) == {
        "scenes": 4, "footage": 2, "aiImages": 1, "titleCards": 1, "checked": 1}
    assert export_gate.visual_summary(None) == {
        "scenes": 0, "footage": 0, "aiImages": 0, "titleCards": 0, "checked": 0}


def test_a_delivered_flagged_clip_carries_counts_and_no_diagnostics(monkeypatch):
    import api_beta
    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "false")
    meta = {"needsSceneReview": True, "unresolvedScenes": [{"beat": 1}],
            "attribution": [{"provider": "cloudflare", "media_type": "generated",
                             "provenance_state": "AI_UNVERIFIED", "aiRescue": {"prompt": "secret prompt"}}]}
    clip = SimpleNamespace(id="c1", job_id="j1", display_name="v.mp4", size_bytes=1,
                           duration_seconds=1.0, meta=meta, expires_at=None)
    body = api_beta._clip_json(clip, user=None)
    assert body["state"] == "needs_review" and body["held"] is False
    assert body["downloadPath"] == "/api/clips/c1/download"
    assert body["visuals"] == {"scenes": 1, "footage": 0, "aiImages": 1, "titleCards": 0, "checked": 0}
    assert "secret prompt" not in repr(body) and "provenance_state" not in repr(body)


def test_the_creation_screen_is_told_what_visuals_to_expect(monkeypatch):
    import faceless_service
    monkeypatch.setenv("SCENE_VISION_ENABLED", "false")
    monkeypatch.setenv("VISUAL_AI_UNVERIFIED_RESCUE", "true")
    capability = faceless_service.describe_capability()
    assert capability["sceneChecks"] is False and capability["aiSceneFill"] is True
    monkeypatch.setenv("VISUAL_AI_UNVERIFIED_RESCUE", "false")
    assert faceless_service.describe_capability()["aiSceneFill"] is False


# --------------------------------------------------------------------------- #
# step 3c: black shots
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    root = tmp_path_factory.mktemp("clips")
    made = {}
    made["visible"] = str(root / "visible.mp4")
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x568:r=25:d=6", "-pix_fmt", "yuv420p", made["visible"])
    made["black"] = str(root / "black.mp4")
    ffmpeg("-f", "lavfi", "-i", "color=c=black:s=320x568:r=25:d=6", "-pix_fmt", "yuv420p", made["black"])
    made["dark_but_visible"] = str(root / "dim.mp4")
    ffmpeg("-f", "lavfi", "-i", "color=c=0x404040:s=320x568:r=25:d=6", "-pix_fmt", "yuv420p", made["dark_but_visible"])
    made["black_opening"] = str(root / "opening.mp4")
    ffmpeg("-f", "lavfi", "-i", "color=c=black:s=320x568:r=25:d=2.4",
           "-f", "lavfi", "-i", "testsrc2=s=320x568:r=25:d=6",
           "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-pix_fmt", "yuv420p",
           made["black_opening"])
    made["garbage"] = str(root / "garbage.mp4")
    with open(made["garbage"], "wb") as handle:
        handle.write(b"not a video")
    return made


def test_visible_footage_starts_at_zero(clips):
    assert stock_media.visible_start(clips["visible"], 2.0) == 0.0
    assert stock_media.visible_start(clips["dark_but_visible"], 2.0) == 0.0


def test_a_black_opening_is_skipped(clips):
    assert stock_media.visible_start(clips["black_opening"], 1.5) == 3.0


def test_a_clip_black_throughout_is_refused(clips):
    assert stock_media.visible_start(clips["black"], 2.0) is None


def test_an_unmeasurable_file_changes_nothing(clips):
    assert stock_media.visible_start(clips["garbage"], 2.0) == 0.0


def _asset(asset_id):
    return Asset(provider="pexels", media_type="video", asset_id=asset_id, title="ocean waves",
                 source_url=f"https://example.com/{asset_id}", attribution_url=f"https://example.com/{asset_id}",
                 download_url=f"https://example.com/{asset_id}.mp4", author="A", license="Pexels License",
                 license_url="https://www.pexels.com/license/", width=1080, height=1920, duration=30.0,
                 verified_standalone_rights=True)


@pytest.fixture()
def pool(monkeypatch, tmp_path):
    monkeypatch.setenv("PEXELS_API_KEY", "x")
    monkeypatch.setenv("SCENE_VISION_ENABLED", "false")
    monkeypatch.setenv("RENDER_VISUAL_INTELLIGENCE", "false")
    monkeypatch.delenv("VISUAL_FALLBACK_ENGINE", raising=False)
    monkeypatch.delenv("VISUAL_AI_UNVERIFIED_RESCUE", raising=False)

    def use(mapping):
        monkeypatch.setattr(stock_media, "_search_cached", lambda *a, **k: [_asset(i) for i in mapping])
        monkeypatch.setattr(stock_media, "download_cached",
                            lambda asset, query, cache_dir, variant="full":
                            (mapping[asset.asset_id], asset.provenance(query) | {"variant": variant}))
    return use


def test_selection_skips_a_black_clip_for_the_next_candidate(pool, clips, tmp_path):
    pool({"black": clips["black"], "good": clips["visible"]})
    used = set()
    path, credit, _ = stock_media.fetch(["ocean waves"], 2.0, str(tmp_path), log=lambda m: None, exclude=used)
    assert credit["asset_id"] == "good" and path == clips["visible"]
    assert used == {"pexels:good"}


def test_a_black_opening_reaches_the_segment_as_its_start(pool, clips, tmp_path):
    pool({"opening": clips["black_opening"]})
    beat = faceless_local._Beat(narration="Waves roll in.", visual_query="ocean waves")
    entry = faceless_local._one_shot(beat, 1.5, ["ocean waves"], set(), str(tmp_path), 0, 0, 1,
                                     lambda m: None)
    assert entry["provenance"]["asset_id"] == "opening"
    assert entry["start"] == 3.0 and entry["provenance"]["sourceStart"] == 3.0


# --------------------------------------------------------------------------- #
# step 3a/3b: AI images - framing and variety
# --------------------------------------------------------------------------- #

def _noise_png(path, size):
    Image.effect_noise(size, 48).convert("RGB").save(path, "PNG")
    return path


def test_a_square_image_keeps_its_whole_picture_in_a_vertical_frame(tmp_path, monkeypatch):
    still = _noise_png(str(tmp_path / "square.png"), (1024, 1024))
    out = visual_fallback.compose_vertical_video(still, 2.0, str(tmp_path / "v.mp4"), 1024, 1024)
    assert ffprobe_size(out) == (1080, 1920)


def test_a_vertical_image_still_uses_the_plain_fill(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(visual_fallback, "convert_image_to_video",
                        lambda image, duration, out: calls.append(image) or out)
    visual_fallback.compose_vertical_video("tall.png", 2.0, str(tmp_path / "v.mp4"), 768, 1344)
    assert calls == ["tall.png"]


@pytest.fixture()
def rescue_env(monkeypatch):
    monkeypatch.setenv("VISUAL_AI_UNVERIFIED_RESCUE", "true")
    monkeypatch.setattr(scene_vision, "verify",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no vision on the rescue path")))
    monkeypatch.setattr(visual_fallback, "compose_vertical_video",
                        lambda image, duration, out, width, height: open(out, "wb").write(b"v") and out)


class ScriptedGenerator(visual_fallback.VisualGenerator):
    """Returns the given image sizes/seeds in order and records every spec."""

    def __init__(self, tmp_path, images):
        self.tmp_path, self.images, self.specs = tmp_path, list(images), []

    def generate(self, spec):
        self.specs.append(spec)
        seed = self.images.pop(0)
        path = str(self.tmp_path / f"gen_{len(self.specs)}.png")
        Image.effect_noise((768, 1344), 48 + seed).convert("RGB").save(path, "PNG")
        if seed == 0:       # an exact repeat of the first image
            Image.open(str(self.tmp_path / "gen_1.png")).save(path, "PNG")
        return path, {"status": visual_fallback.STATUS_AI_SUCCEEDED, "provider": "cloudflare_workers_ai",
                      "prompt": visual_fallback.build_cloudflare_prompt(spec), "prompt_hash": str(seed)}


def _rescue(tmp_path, used, generator, shot_index, query):
    beat = faceless_local._Beat(narration="The sea rises.", visual_query="ocean")
    must = scene_vision.MustShow(subject="the ocean", action="rising", setting="a coastal city",
                                 relationship="", forbidden=[])
    return visual_fallback.rescue_shot_unverified(
        span=3.0, beat=beat, beat_index=1, shot_index=shot_index, must_show=must, query=query,
        failure_category="TRUE_STOCK_SCARCITY", used=used, out_dir=str(tmp_path),
        log=lambda m: None, generator=generator)


def test_each_shot_asks_for_its_own_subject_and_a_different_view(tmp_path, rescue_env):
    generator = ScriptedGenerator(tmp_path, [1, 2])
    used = set()
    first = _rescue(tmp_path, used, generator, 0, "hurricane winds bending palm trees")
    second = _rescue(tmp_path, used, generator, 1, "giant wave hitting skyscrapers")
    assert first and second
    subjects = [spec.ai_spec.subject for spec in generator.specs]
    compositions = [spec.ai_spec.composition for spec in generator.specs]
    assert subjects == ["hurricane winds bending palm trees", "giant wave hitting skyscrapers"]
    assert compositions[0] != compositions[1]
    assert first["provenance"]["aiRescue"]["framing"] != second["provenance"]["aiRescue"]["framing"]


def test_a_near_copy_of_an_earlier_image_is_regenerated_once(tmp_path, rescue_env):
    generator = ScriptedGenerator(tmp_path, [1, 0, 3])      # shot two first returns a repeat of shot one
    used = set()
    assert _rescue(tmp_path, used, generator, 0, "palm trees in a storm") is not None
    second = _rescue(tmp_path, used, generator, 1, "wave over a city")
    assert second is not None and len(generator.specs) == 3
    audit = second["provenance"]["aiRescue"]
    assert audit["nearDuplicateRetry"] is True and audit["nearDuplicate"] is False and audit["attempts"] == 2
    assert generator.specs[2].feedback_rejection
    assert second["provenance"]["provenance_state"] == visual_fallback.AI_UNVERIFIED


# --------------------------------------------------------------------------- #
# step 3d: segments two at a time
# --------------------------------------------------------------------------- #

def _assemble_with(monkeypatch, tmp_path, segment):
    monkeypatch.setattr(faceless_local, "_segment", segment)
    monkeypatch.setattr(faceless_local, "_finish_assembly", lambda script, segs, *a, **k: segs)
    shots = [{"path": f"clip{i}.mp4", "seconds": 1.0, "start": 0.0} for i in range(6)]
    return faceless_local.assemble(None, [], [], "vo.wav", str(tmp_path), log=lambda m: None, shot_list=shots)


def test_segments_are_built_two_at_a_time_in_order(monkeypatch, tmp_path):
    monkeypatch.delenv("FACELESS_SEGMENT_CONCURRENCY", raising=False)
    active, peak, built, lock = [0], [0], [], threading.Lock()

    def segment(src, seconds, out, push_in, start=0.0):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        built.append(out)
        with lock:
            active[0] -= 1

    segs = _assemble_with(monkeypatch, tmp_path, segment)
    assert peak[0] == 2
    assert segs == [os.path.join(str(tmp_path), f"seg_{i:02d}.mp4") for i in range(6)]
    assert sorted(built) == segs


def test_one_worker_restores_the_sequential_build(monkeypatch, tmp_path):
    monkeypatch.setenv("FACELESS_SEGMENT_CONCURRENCY", "1")
    order = []
    _assemble_with(monkeypatch, tmp_path, lambda src, seconds, out, push_in, start=0.0: order.append(out))
    assert order == [os.path.join(str(tmp_path), f"seg_{i:02d}.mp4") for i in range(6)]


def test_a_segment_that_fails_in_parallel_is_rebuilt_alone(monkeypatch, tmp_path):
    monkeypatch.delenv("FACELESS_SEGMENT_CONCURRENCY", raising=False)
    attempts = {}

    def flaky(src, seconds, out, push_in, start=0.0):
        attempts[out] = attempts.get(out, 0) + 1
        if out.endswith("seg_03.mp4") and attempts[out] == 1:
            raise subprocess.CalledProcessError(1, "ffmpeg")

    segs = _assemble_with(monkeypatch, tmp_path, flaky)
    assert len(segs) == 6 and attempts[segs[3]] == 2


def test_a_segment_that_fails_twice_still_fails_the_render(monkeypatch, tmp_path):
    monkeypatch.delenv("FACELESS_SEGMENT_CONCURRENCY", raising=False)

    def broken(src, seconds, out, push_in, start=0.0):
        if out.endswith("seg_02.mp4"):
            raise subprocess.CalledProcessError(1, "ffmpeg")

    with pytest.raises(subprocess.CalledProcessError):
        _assemble_with(monkeypatch, tmp_path, broken)
