"""TEMPORARY BETA: unverified Cloudflare rescue for shots stock cannot fill.

FIRST-PARTY TEST.

With VISUAL_AI_UNVERIFIED_RESCUE on, a shot whose stock search genuinely found
nothing gets one Cloudflare image instead of a gradient card. The image is
checked technically (a whole, sane image) but never by the vision verifier,
so it ships as AI_UNVERIFIED with needsReview - and must never be mistaken
for VERIFIED_AI or any other verified state.

Every test fails if the vision verifier is called, and the Cloudflare Worker is
faked at the HTTP layer so the real provider adapter runs.
"""

import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest
from PIL import Image

import faceless_local
import scene_review
import scene_vision
import stock_media
import visual_fallback
from stock_media import Asset

WORKER_URL = "https://worker.invalid/generate"


def _image_bytes(size=(768, 1344), fmt="PNG") -> bytes:
    """A real image with enough detail to be a sane generation (well over 2 KB)."""
    image = Image.effect_noise(size, 48).convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format=fmt)
    return buffer.getvalue()


class FakeWorker:
    """Stands in for urllib.request.urlopen against the Cloudflare Worker."""

    def __init__(self, body: bytes):
        self.body = body
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(json.loads(request.data.decode("utf-8")))
        response = MagicMock()
        response.status = 200
        response.headers = {"Content-Type": "image/png"}
        response.read.return_value = self.body
        return response


@pytest.fixture(autouse=True)
def beta_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("SCENE_VISION_ENABLED", "false")
    monkeypatch.setenv("RENDER_VISUAL_INTELLIGENCE", "false")
    monkeypatch.delenv("VISUAL_FALLBACK_ENGINE", raising=False)
    monkeypatch.delenv("AI_VISUAL_DEBUG_DIR", raising=False)
    monkeypatch.setenv("VISUAL_AI_UNVERIFIED_RESCUE", "true")
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_URL", WORKER_URL)
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "test-key-not-real")
    monkeypatch.setenv("PEXELS_API_KEY", "x")

    def no_vision(*args, **kwargs):
        raise AssertionError("the vision verifier must not be called on the rescue path")

    monkeypatch.setattr(scene_vision, "verify", no_vision)


@pytest.fixture()
def worker(monkeypatch):
    fake = FakeWorker(_image_bytes())
    monkeypatch.setattr(visual_fallback.urllib.request, "urlopen", fake)
    return fake


@pytest.fixture()
def cheap_video(monkeypatch):
    """Image-to-video conversion without ffmpeg, for the logic tests."""
    made = []

    def convert(image_path, duration, out_video_path):
        with open(out_video_path, "wb") as handle:
            handle.write(b"segment")
        made.append(out_video_path)
        return out_video_path

    monkeypatch.setattr(visual_fallback, "convert_image_to_video", convert)
    return made


@pytest.fixture()
def cheap_card(monkeypatch):
    cards = []

    def card(query, dest, seconds, idx):
        with open(dest, "wb") as handle:
            handle.write(b"card")
        cards.append(dest)

    monkeypatch.setattr(faceless_local, "_gradient_card", card)
    return cards


def _must_show():
    return scene_vision.MustShow(subject="frozen ocean surface", action="ice spreading",
                                 setting="dark polar sea", relationship="", forbidden=["people"])


def _beat():
    return faceless_local._Beat(narration="The oceans freeze from the top down.",
                                visual_query="frozen dark ocean")


def _rescue(tmp_path, used=None, category="TRUE_STOCK_SCARCITY", budget=None):
    return visual_fallback.rescue_shot_unverified(
        span=3.0, beat=_beat(), beat_index=2, shot_index=1, must_show=_must_show(),
        query="frozen dark ocean", failure_category=category,
        used=set() if used is None else used, out_dir=str(tmp_path),
        log=lambda message: None, budget=budget)


def _asset(asset_id):
    return Asset(provider="pexels", media_type="video", asset_id=asset_id,
                 title="frozen dark ocean", source_url=f"https://example.com/{asset_id}",
                 attribution_url=f"https://example.com/{asset_id}",
                 download_url=f"https://example.com/{asset_id}.mp4", author="A",
                 license="Pexels License", license_url="https://www.pexels.com/license/",
                 width=1080, height=1920, duration=30.0, verified_standalone_rights=True)


def _stock(monkeypatch, tmp_path, pool):
    monkeypatch.setattr(stock_media, "_search_cached", lambda *a, **k: list(pool))

    def download(asset, query, cache_dir, variant="full"):
        path = tmp_path / f"{asset.asset_id}.mp4"
        path.write_bytes(b"clip")
        return str(path), asset.provenance(query) | {"variant": variant}

    monkeypatch.setattr(stock_media, "download_cached", download)


def _shot(tmp_path, used, index=0, traces=None):
    return faceless_local._one_shot(_beat(), 3.0, ["frozen dark ocean"], used, str(tmp_path),
                                    2, index, 3, lambda message: None, traces=traces)


# --------------------------------------------------------------------------- #
# generation → AI_UNVERIFIED
# --------------------------------------------------------------------------- #

def test_a_successful_generation_ships_as_ai_unverified(tmp_path, worker, cheap_video):
    used = set()
    rescued = _rescue(tmp_path, used)
    assert rescued is not None
    prov = rescued["provenance"]
    assert prov["provenance_state"] == visual_fallback.AI_UNVERIFIED
    assert prov["verification_state"] == visual_fallback.AI_UNVERIFIED
    assert prov["provider"] == "cloudflare"
    assert prov["verified"] is False and prov["needsReview"] is True
    assert prov["verificationStatus"] == "fallback_unverified"
    assert prov["sceneId"] == "3:2" and prov["beat"] == 3 and prov["shot"] == 2
    audit = prov["aiRescue"]
    assert audit["visionVerified"] is False
    assert audit["stockFailureCategory"] == "TRUE_STOCK_SCARCITY"
    assert audit["prompt"] and audit["promptHash"] and audit["generatedAt"]
    assert audit["image"]["format"] == "PNG" and (audit["image"]["width"], audit["image"]["height"]) == (768, 1344)
    assert prov["asset_id"] == f"cf-{audit['image']['sha256'][:16]}"
    assert f"cloudflare:{prov['asset_id']}" in used
    assert rescued["path"] in cheap_video and len(worker.requests) == 1


def test_the_rescue_segment_is_a_playable_vertical_video(tmp_path, worker):
    """The one test with real ffmpeg: the image becomes a usable segment."""
    import subprocess
    rescued = _rescue(tmp_path)
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height", "-of", "csv=p=0", rescued["path"]],
                           capture_output=True, text=True, check=True)
    assert probe.stdout.strip() == "1080,1920"


# --------------------------------------------------------------------------- #
# invalid responses are rejected
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("body", [
    pytest.param(b"<html>worker error</html>" * 200, id="not-an-image"),
    pytest.param(_image_bytes()[:40_000], id="truncated-png"),
    pytest.param(_image_bytes(size=(96, 96)), id="too-small"),
    pytest.param(_image_bytes(size=(2048, 256)), id="absurd-aspect"),
    pytest.param(b"", id="empty-body"),
])
def test_a_corrupt_or_unusable_response_is_rejected(tmp_path, monkeypatch, cheap_video, body):
    monkeypatch.setattr(visual_fallback.urllib.request, "urlopen", FakeWorker(body))
    used = set()
    assert _rescue(tmp_path, used) is None
    assert used == set(), "a rejected image must not hold a reservation"
    assert cheap_video == []


def test_the_validator_catches_truncation_that_a_header_check_would_miss(tmp_path):
    whole = tmp_path / "whole.png"
    whole.write_bytes(_image_bytes())
    cut = tmp_path / "cut.png"
    cut.write_bytes(whole.read_bytes()[: len(whole.read_bytes()) // 2])
    assert visual_fallback.validate_generated_image(str(whole))[0] is not None
    info, reason = visual_fallback.validate_generated_image(str(cut))
    assert info is None and "decodable" in reason


# --------------------------------------------------------------------------- #
# only when stock genuinely failed
# --------------------------------------------------------------------------- #

def test_cloudflare_is_not_called_when_stock_has_a_clip(tmp_path, monkeypatch, worker, cheap_card):
    _stock(monkeypatch, tmp_path, [_asset("real")])
    entry = _shot(tmp_path, set())
    assert entry["provenance"]["provider"] == "pexels"
    assert worker.requests == [] and cheap_card == []


def test_stock_exhaustion_invokes_the_rescue(tmp_path, monkeypatch, worker, cheap_video, cheap_card):
    _stock(monkeypatch, tmp_path, [])
    traces = []
    entry = _shot(tmp_path, set(), traces=traces)
    prov = entry["provenance"]
    assert prov["provider"] == "cloudflare"
    assert prov["provenance_state"] == visual_fallback.AI_UNVERIFIED
    assert prov["aiRescue"]["stockFailureCategory"] == "QUERY_FAILURE"
    assert len(worker.requests) == 1 and cheap_card == []
    assert traces[0].final_provenance == visual_fallback.AI_UNVERIFIED
    assert traces[0].gemini_calls == 0


@pytest.mark.parametrize("category", ["VISION_REJECTION", "BUDGET_EXHAUSTION", None, "no_verified_candidate"])
def test_failures_that_mean_footage_existed_never_invoke_the_rescue(tmp_path, worker, cheap_video, category):
    assert _rescue(tmp_path, category=category) is None
    assert worker.requests == []


def test_a_failed_generation_keeps_the_gradient_card(tmp_path, monkeypatch, cheap_card):
    monkeypatch.setattr(visual_fallback.urllib.request, "urlopen", FakeWorker(b"garbage" * 1000))
    _stock(monkeypatch, tmp_path, [])
    entry = _shot(tmp_path, set())
    assert entry["provenance"]["provider"] == "rshorts-generated"
    assert len(cheap_card) == 1


# --------------------------------------------------------------------------- #
# the feature flag
# --------------------------------------------------------------------------- #

def test_turning_the_flag_off_restores_gradient_cards(tmp_path, monkeypatch, worker, cheap_card):
    monkeypatch.setenv("VISUAL_AI_UNVERIFIED_RESCUE", "false")
    _stock(monkeypatch, tmp_path, [])
    entry = _shot(tmp_path, set())
    assert entry["provenance"]["provider"] == "rshorts-generated"
    assert worker.requests == [] and len(cheap_card) == 1


def test_the_flag_is_off_by_default(monkeypatch):
    monkeypatch.delenv("VISUAL_AI_UNVERIFIED_RESCUE", raising=False)
    assert visual_fallback.is_ai_unverified_rescue_enabled() is False


def test_the_job_ai_shot_ceiling_applies(tmp_path, worker, cheap_video):
    class Spent:
        def claim_ai_shot(self):
            return False
    assert _rescue(tmp_path, budget=Spent()) is None
    assert worker.requests == []


# --------------------------------------------------------------------------- #
# never confused with a verified state
# --------------------------------------------------------------------------- #

def test_ai_unverified_is_not_a_verified_or_renderable_state(tmp_path, worker, cheap_video):
    assert visual_fallback.AI_UNVERIFIED != visual_fallback.VERIFIED_AI
    assert visual_fallback.AI_UNVERIFIED not in visual_fallback.RENDERABLE_PROVENANCE_STATES
    prov = _rescue(tmp_path)["provenance"]
    assert not any(str(value).startswith("VERIFIED") for value in prov.values() if isinstance(value, str))
    # The scene model reports it as itself - not VERIFIED_AI, and not the
    # VERIFIED_PROCEDURAL its fallback flag would otherwise map to.
    assert scene_review.determine_provenance(prov) == "AI_UNVERIFIED"
    assert scene_review._safe_status(prov) == "needs_review"


def test_existing_verified_states_are_unchanged():
    assert visual_fallback.RENDERABLE_PROVENANCE_STATES == {
        "VERIFIED_STOCK", "VERIFIED_REAL_SOURCE", "VERIFIED_AI", "VERIFIED_PROCEDURAL"}
    assert visual_fallback.PLACEHOLDER_PROVENANCE_STATES == {"PROCEDURAL_UNVERIFIED"}
    assert scene_review.determine_provenance({"provenance_state": "VERIFIED_AI"}) == "VERIFIED_AI"
    assert scene_review.determine_provenance(
        {"provider": "cloudflare", "verificationStatus": "verified"}) == "VERIFIED_AI"
    assert scene_review.determine_provenance(
        {"provider": "pexels", "verificationStatus": "verified"}) == "VERIFIED_STOCK"
    assert scene_review.determine_provenance({"provider": "rshorts-generated"}) == "VERIFIED_PROCEDURAL"


# --------------------------------------------------------------------------- #
# the duplicate-clip reservation still holds
# --------------------------------------------------------------------------- #

def test_concurrent_stock_shots_stay_distinct_with_the_rescue_on(tmp_path, monkeypatch, worker, cheap_card):
    _stock(monkeypatch, tmp_path, [_asset("a"), _asset("b"), _asset("c"), _asset("d")])
    used = set()
    with ThreadPoolExecutor(max_workers=3) as pool:
        entries = list(pool.map(lambda index: _shot(tmp_path, used, index), range(3)))
    keys = [f"{e['provenance']['provider']}:{e['provenance']['asset_id']}" for e in entries]
    assert len(set(keys)) == 3 and all(key.startswith("pexels:") for key in keys)
    assert worker.requests == []


def test_an_identical_generated_image_is_not_used_twice(tmp_path, worker, cheap_video):
    used = set()
    assert _rescue(tmp_path, used) is not None
    assert _rescue(tmp_path, used) is None, "the same image twice in one short is a repeat"
