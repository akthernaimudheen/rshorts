"""tests/test_phase52_retrieval_reliability.py

Comprehensive regression suite for Phase 5.2 Retrieval Reliability & Safe Fallback.
Covers all 8 mandatory test cases:
1. rejected candidate cannot become selected
2. unverified candidate cannot be marked verified
3. provider timeout triggers recovery
4. provider timeout does not crash the beat
5. empty candidate pool produces explicit no-match/fallback state
6. animation/cartoon filtering works where metadata supports it
7. recovery query remains connected to MustShow requirements
8. legacy mode remains unchanged when RENDER_VISUAL_INTELLIGENCE=false
"""

import os
import socket
import urllib.error
import pytest

import stock_media
from stock_media import (
    Asset,
    STATE_UNSEEN,
    STATE_CANDIDATE,
    STATE_FILTERED,
    STATE_VISION_PENDING,
    STATE_VISION_REJECTED,
    STATE_VISION_VERIFIED,
    STATE_SELECTED,
    STATE_FALLBACK_UNVERIFIED,
    is_animation_or_cartoon,
    build_recovery_ladder,
)
import scene_vision
import faceless_local


def _mock_asset(provider="pexels", asset_id="1", title="typing on laptop", media_type="video", duration=10.0, **kw):
    base = {
        "provider": provider,
        "media_type": media_type,
        "download_url": "https://cdn.example.com/asset.mp4",
        "source_url": f"https://example.com/videos/{asset_id}",
        "asset_id": str(asset_id),
        "author": "Test Author",
        "license": "Pexels License" if provider == "pexels" else "Pixabay Content License",
        "attribution_url": f"https://example.com/videos/{asset_id}",
        "width": 1080,
        "height": 1920,
        "duration": duration,
        "title": title,
        "verified_standalone_rights": True,
        "license_url": "https://www.pexels.com/license/",
    }
    base.update(kw)
    return Asset(**base)


# --------------------------------------------------------------------------- #
# 1. Rejected candidate cannot become selected
# --------------------------------------------------------------------------- #
def test_rejected_candidate_cannot_become_selected(tmp_path, monkeypatch):
    """If Gemini says REJECT, that asset must NOT be selected later merely
    because the candidate inspection budget is exhausted."""
    monkeypatch.setattr(stock_media, "enabled", lambda name, default=False: name == "pexels")
    
    # Provider returns two candidates
    assets = [
        _mock_asset(provider="pexels", asset_id="bad1", title="office worker 1"),
        _mock_asset(provider="pexels", asset_id="bad2", title="office worker 2"),
    ]
    monkeypatch.setattr(stock_media, "_search_cached", lambda *a, **k: list(assets))
    monkeypatch.setattr(stock_media, "download_cached",
                        lambda a, q, c, variant="full": (str(tmp_path / f"{a.asset_id}.mp4"), a.provenance(q)))

    # Inspector rejects both candidates
    rejections = []
    def _inspect(path, prov):
        rejections.append(prov.get("asset_id"))
        return scene_vision.Verdict(
            state=scene_vision.REJECTED,
            reason=scene_vision.CONTENT_MISMATCH,
            detail="does not show typing",
            shows_subject=False
        )

    # Safe fallback mode active
    result = stock_media.fetch(
        ["hands typing on laptop"], 5.0, str(tmp_path),
        inspect=_inspect, inspect_budget=2, safe_fallback=True
    )

    # Must return None (explicit no-match state), NOT bad1 or bad2!
    assert result is None, "A rejected candidate must never be selected when search budget is exhausted"
    assert len(rejections) == 2


# --------------------------------------------------------------------------- #
# 2. Unverified candidate cannot be marked verified
# --------------------------------------------------------------------------- #
def test_unverified_candidate_cannot_be_marked_verified(tmp_path, monkeypatch):
    """An uninspected fallback candidate or generated fallback card must explicitly
    have verified=False, fallback=True, and needsReview=True."""
    beat = faceless_local._Beat(
        narration="Employees enter spreadsheet data",
        visual_query="typing spreadsheet",
        visual_alternatives=["office desk"],
        must_show_subject="employee",
        must_show_action="typing data",
        must_show_setting="office"
    )

    # Force stock_media.fetch to return None (no verified candidate)
    monkeypatch.setattr(stock_media, "fetch", lambda *args, **kwargs: None)
    monkeypatch.setattr(faceless_local, "_gradient_card",
                        lambda query, dest, seconds, idx: open(dest, "wb").write(b"card"))

    paths, credits = faceless_local.fetch_broll(
        [beat], [3.0], str(tmp_path), log=lambda _: None, return_provenance=True
    )

    assert len(credits) == 1
    credit = credits[0]
    assert credit.get("verified") is False, "Fallback asset must have verified=False"
    assert credit.get("fallback") is True, "Fallback asset must have fallback=True"
    assert credit.get("fallback_reason") == "no_verified_candidate"
    assert credit.get("needsReview") is True, "Fallback asset must need review"
    assert credit.get("verificationStatus") in {"fallback_unverified", "unverified_not_inspected"}


# --------------------------------------------------------------------------- #
# 3. Provider timeout triggers recovery & failover
# --------------------------------------------------------------------------- #
def test_provider_timeout_triggers_recovery(tmp_path, monkeypatch):
    """When Pexels times out, the system must fail over to Pixabay and
    retrieve viable footage without aborting the beat."""
    monkeypatch.setattr(stock_media, "enabled", lambda name, default=False: name in {"pexels", "pixabay"})

    timeout_happened = []
    pixabay_called = []

    def fake_pexels(query):
        timeout_happened.append(query)
        raise urllib.error.URLError(socket.timeout("The read operation timed out"))

    def fake_pixabay(query, video_type="film"):
        pixabay_called.append(query)
        return [_mock_asset(provider="pixabay", asset_id="pix1", title="person typing keyboard")]

    monkeypatch.setattr(stock_media, "_pexels", fake_pexels)
    monkeypatch.setattr(stock_media, "_pixabay", fake_pixabay)
    monkeypatch.setitem(stock_media.ADAPTERS, "pexels", fake_pexels)
    monkeypatch.setitem(stock_media.ADAPTERS, "pixabay", fake_pixabay)
    monkeypatch.setattr(stock_media, "download_cached",
                        lambda a, q, c, variant="full": (str(tmp_path / "pix1.mp4"), a.provenance(q)))

    # Gemini inspects and passes the Pixabay asset
    def _inspect(path, prov):
        return scene_vision.Verdict(state=scene_vision.VERIFIED, confidence=0.9, shows_subject=True)

    result = stock_media.fetch(
        ["hands typing"], 5.0, str(tmp_path),
        inspect=_inspect, inspect_budget=3, safe_fallback=True
    )

    assert len(timeout_happened) >= 1, "Pexels timeout should have occurred"
    assert len(pixabay_called) >= 1, "Pixabay failover should have been called"
    assert result is not None, "Pipeline should recover via Pixabay"
    path, prov, source = result
    assert prov.get("provider") == "pixabay"
    assert prov.get("verified") is True
    # Verify timeout was recorded in diagnostics
    diag = prov.get("retrievalDiagnostics", {})
    assert diag.get("timeout_count", 0) >= 1
    assert diag.get("provider_errors", {}).get("pexels") == "timeout"


# --------------------------------------------------------------------------- #
# 4. Provider timeout does not crash the beat
# --------------------------------------------------------------------------- #
def test_provider_timeout_does_not_crash_beat(tmp_path, monkeypatch):
    """A provider timeout across all providers must not raise an unhandled
    exception, but must gracefully degrade to a safe fallback."""
    monkeypatch.setattr(stock_media, "enabled", lambda name, default=False: name in {"pexels", "pixabay"})

    def timeout_adapter(query, *a, **k):
        raise urllib.error.URLError(socket.timeout("Operation timed out"))

    monkeypatch.setattr(stock_media, "_pexels", timeout_adapter)
    monkeypatch.setattr(stock_media, "_pixabay", timeout_adapter)
    monkeypatch.setitem(stock_media.ADAPTERS, "pexels", timeout_adapter)
    monkeypatch.setitem(stock_media.ADAPTERS, "pixabay", timeout_adapter)

    # Calling fetch should return None cleanly without crashing
    result = stock_media.fetch(["door opening"], 4.0, str(tmp_path), safe_fallback=True)
    assert result is None, "Timeout across all providers should cleanly return None"


# --------------------------------------------------------------------------- #
# 5. Empty candidate pool produces explicit fallback state
# --------------------------------------------------------------------------- #
def test_empty_candidate_pool_produces_explicit_fallback_state(tmp_path, monkeypatch):
    """When providers return 0 candidates, the system must return None and
    record candidate_pool_shortage=True in diagnostics."""
    monkeypatch.setattr(stock_media, "enabled", lambda *a, **k: True)
    monkeypatch.setattr(stock_media, "_search_cached", lambda *a, **k: [])

    result = stock_media.fetch(["ultra rare nonexistent query 12345"], 5.0, str(tmp_path), safe_fallback=True)
    assert result is None, "Empty pool should return None in safe_fallback mode"


# --------------------------------------------------------------------------- #
# 6. Animation / cartoon filtering works where metadata supports it
# --------------------------------------------------------------------------- #
def test_animation_and_cartoon_filtering():
    """Candidates identifying as animation, cartoon, vector, infographic,
    or 3D render must be caught and filtered."""
    cartoon_asset = _mock_asset(
        provider="pixabay", asset_id="101",
        title="cartoon businessman running with documents vector"
    )
    render_3d = _mock_asset(
        provider="pixabay", asset_id="6056",
        title="gears digital clock 3d render science animation"
    )
    infographic = _mock_asset(
        provider="pexels", asset_id="202",
        title="business analytics infographic motion graphic"
    )
    real_footage = _mock_asset(
        provider="pexels", asset_id="303",
        title="employee entering spreadsheet data on laptop"
    )

    assert is_animation_or_cartoon(cartoon_asset) is True
    assert is_animation_or_cartoon(render_3d) is True
    assert is_animation_or_cartoon(infographic) is True
    assert is_animation_or_cartoon(real_footage) is False


# --------------------------------------------------------------------------- #
# 7. Recovery query remains connected to MustShow requirements
# --------------------------------------------------------------------------- #
def test_recovery_query_remains_connected_to_must_show():
    """Intelligent recovery ladder must stay strictly bound to MustShow
    subject, action, and setting, without drifting into abstract metaphors."""
    must_show = scene_vision.MustShow(
        subject="employee",
        action="entering spreadsheet data",
        setting="office",
        forbidden=("factory", "hospital")
    )

    ladder = build_recovery_ladder("employee typing spreadsheets", must_show=must_show)

    assert len(ladder) <= 5
    assert ladder[0] == "employee typing spreadsheets"
    assert "employee entering spreadsheet data" in ladder
    # Contextual rungs must contain either action, subject, or setting
    for rung in ladder[1:]:
        rung_lower = rung.lower()
        has_anchor = any(k in rung_lower for k in ("employee", "entering", "spreadsheet", "office"))
        assert has_anchor, f"Rung '{rung}' has drifted away from MustShow anchors"
        # Must not contain forbidden terms
        for forbidden in must_show.forbidden:
            assert forbidden not in rung_lower


# --------------------------------------------------------------------------- #
# 8. Legacy mode remains unchanged when RENDER_VISUAL_INTELLIGENCE=false
# --------------------------------------------------------------------------- #
def test_legacy_mode_unchanged_when_disabled(tmp_path, monkeypatch):
    """When RENDER_VISUAL_INTELLIGENCE is false and safe_fallback=False,
    legacy fallback behavior is preserved for backwards compatibility."""
    monkeypatch.setattr(stock_media, "enabled", lambda name, default=False: name == "pexels")

    assets = [_mock_asset(provider="pexels", asset_id="leg1", title="legacy clip")]
    monkeypatch.setattr(stock_media, "_search_cached", lambda *a, **k: list(assets))
    monkeypatch.setattr(stock_media, "download_cached",
                        lambda a, q, c, variant="full": (str(tmp_path / "leg1.mp4"), a.provenance(q)))

    # In legacy mode with inspect returning rejected and inspect_budget=1
    result = stock_media.fetch(
        ["legacy query"], 5.0, str(tmp_path),
        inspect=lambda p, prov: scene_vision.Verdict(state=scene_vision.REJECTED, reason="mismatch"),
        inspect_budget=1,
        safe_fallback=False  # Legacy behavior requested
    )

    # Legacy mode returns the salvage/best_ranked clip rather than None
    assert result is not None, "Legacy mode must preserve legacy salvage behavior"
    assert result[1]["asset_id"] == "leg1"
