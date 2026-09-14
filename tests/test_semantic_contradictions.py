import pytest
import os
from unittest.mock import patch, MagicMock

import stock_media
from stock_media import Asset, relevance_score, detect_semantic_contradiction
import scene_vision
from scene_vision import MustShow, Verdict, REJECTED, VERIFIED, SEMANTIC_CONTRADICTION


def _asset(**kw):
    tags = kw.pop("tags", "")
    base = dict(
        provider="pexels", media_type="video", asset_id="1",
        title="test asset", source_url="https://example.com/a",
        attribution_url="https://example.com/a",
        download_url="https://example.com/a.mp4",
        author="A", license="Pexels License",
        license_url="https://www.pexels.com/license/",
        width=1080, height=1920, duration=10.0,
        verified_standalone_rights=True,
        tags=tags,
    )
    return Asset(**{**base, **kw})


# =========================================================================== #
# SECTION 6 TESTS: Explicit User Verification Cases
# =========================================================================== #

def test_contradiction_solid_vs_liquid():
    """Narration: 'solid material falls from the sky'
    Candidate: 'yellow liquid dripping'
    Expected: REJECT / Contradiction detected
    """
    asset = _asset(asset_id="liq1", title="yellow liquid dripping", tags="liquid, dripping, fluid, drop")
    must_show = MustShow(subject="solid material", action="falling from sky", forbidden=("liquid", "water"))
    
    is_contra, reason = detect_semantic_contradiction(
        asset, query="solid material falling", must_show=must_show, narration="solid material falls from the sky"
    )
    assert is_contra is True
    assert "liquid" in reason.lower() or "forbidden" in reason.lower()


def test_contradiction_zero_gravity_vs_city_architecture():
    """Narration: 'objects float without gravity'
    Candidate: 'city architecture'
    Expected: REJECT / Contradiction detected
    """
    asset = _asset(asset_id="arch1", title="modern city architecture and skyline", tags="city, building, architecture, downtown")
    must_show = MustShow(subject="objects floating", action="floating in space", forbidden=("buildings", "city", "ground"))

    is_contra, reason = detect_semantic_contradiction(
        asset, query="objects float", must_show=must_show, narration="objects float without gravity"
    )
    assert is_contra is True
    assert "architecture" in reason.lower() or "city" in reason.lower() or "forbidden" in reason.lower()


def test_contradiction_frozen_ground_vs_green_grass():
    """Narration: 'frozen ground'
    Candidate: 'green grass'
    Expected: REJECT / Contradiction detected
    """
    asset = _asset(asset_id="grass1", title="vibrant green grass in summer park", tags="green grass, meadow, sunny, spring")
    must_show = MustShow(subject="frozen ground", action="covered in ice", forbidden=("green grass", "summer"))

    is_contra, reason = detect_semantic_contradiction(
        asset, query="frozen ground", must_show=must_show, narration="temperatures plummet over frozen ground"
    )
    assert is_contra is True


def test_contradiction_spreadsheet_data_vs_abstract_blue_error():
    """Narration: 'employee entering spreadsheet data'
    Candidate: 'abstract blue computer error'
    Expected: REJECT or severe penalty
    """
    asset = _asset(asset_id="err1", title="abstract blue computer error glitch animation", tags="abstract, glitch, error, cyber, blue screen")
    must_show = MustShow(subject="employee", action="entering spreadsheet data", setting="office", forbidden=("abstract", "glitch"))

    is_contra, reason = detect_semantic_contradiction(
        asset, query="entering spreadsheet data", must_show=must_show, narration="employee entering spreadsheet data"
    )
    assert is_contra is True
    assert "abstract" in reason.lower() or "error" in reason.lower() or "forbidden" in reason.lower()


def test_relevance_score_severely_penalizes_contradiction():
    """A contradictory asset with high keyword coverage must score lower than a clean asset."""
    # Asset A matches "liquid" from query but contradicts "solid" narration
    bad_asset = _asset(asset_id="bad", title="liquid pouring into cup", tags="pouring, liquid, drink")
    # Asset B matches fewer words but has no contradiction
    good_asset = _asset(asset_id="good", title="ice freezing over barren ground", tags="ice, cold, ground")

    must_show = MustShow(subject="frozen atmosphere", action="freezing solid", forbidden=("beverage", "drink"))
    narration = "the entire atmosphere freezes solid and falls"

    bad_score = relevance_score(bad_asset, "freezing liquid atmosphere", 5.0, must_show=must_show, narration=narration)
    good_score = relevance_score(good_asset, "freezing liquid atmosphere", 5.0, must_show=must_show, narration=narration)

    # bad_score evidence_tier is penalized to -100
    assert bad_score[0] == -100
    assert good_score[0] > bad_score[0]


def test_scene_vision_judge_rejects_contradiction():
    """scene_vision._judge must reject when contradicts=True."""
    frames = [(0.0, b"frame0"), (2.0, b"frame1")]
    raw_response = {
        "shows_subject": True,
        "setting_ok": True,
        "crop_safe": True,
        "contradicts": True,
        "confidence": 0.9,
        "detail": "shows yellow liquid drink instead of solid ice"
    }
    verdict = scene_vision._judge(raw_response, frames)
    assert verdict.state == REJECTED
    assert verdict.reason == SEMANTIC_CONTRADICTION
    assert verdict.usable() is False
    assert verdict.contradicts is True


def test_stock_media_fetch_filters_contradictions_in_safe_mode(tmp_path):
    """stock_media.fetch with safe_fallback=True must pre-filter contradictory candidates."""
    bad_asset = _asset(asset_id="cup1", title="a person pouring liquid into the cup", tags="pouring, drink, cup")
    good_asset = _asset(asset_id="ice1", title="frozen ice crystals forming timelapse", tags="ice, freezing, crystals")

    must_show = MustShow(subject="frozen atmosphere", action="freezing solid", forbidden=("drink", "cup"))

    with patch.object(stock_media, "_search_cached", return_value=[bad_asset, good_asset]):
        with patch.object(stock_media, "download_cached", return_value=(str(tmp_path / "clip.mp4"), {"provider": "pexels", "asset_id": "ice1"})):
            def mock_inspect(path, prov):
                return Verdict(state=VERIFIED, shows_subject=True, confidence=0.85)

            found = stock_media.fetch(
                ["freezing solid"], 5.0, str(tmp_path),
                inspect=mock_inspect, inspect_budget=3,
                must_show=must_show, safe_fallback=True,
                narration="the entire atmosphere freezes solid"
            )
            assert found is not None
            path, credit, source = found
            # Must have selected the good asset, filtering the bad one
            assert credit["asset_id"] == "ice1"


def test_safe_fallback_returns_none_when_no_candidate_verified(tmp_path):
    """stock_media.fetch with safe_fallback=True returns None when no candidate passes verification."""
    asset = _asset(asset_id="test1", title="generic cityscape", tags="city, building")

    with patch.object(stock_media, "_search_cached", return_value=[asset]):
        with patch.object(stock_media, "download_cached", return_value=(str(tmp_path / "clip.mp4"), {"provider": "pexels", "asset_id": "test1"})):
            def mock_inspect(path, prov):
                return Verdict(state=REJECTED, reason=scene_vision.CONTENT_MISMATCH, shows_subject=False)

            found = stock_media.fetch(
                ["space void"], 5.0, str(tmp_path),
                inspect=mock_inspect, inspect_budget=3,
                safe_fallback=True,
                narration="without gravity in deep space"
            )
            # In safe_fallback mode: Must return None, never ship the rejected candidate!
            assert found is None
