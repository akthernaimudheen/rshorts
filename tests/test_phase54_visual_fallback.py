"""tests/test_phase54_visual_fallback.py — Test Suite for Phase 5.4 Visual Fallback Engine."""

import os
import pytest
from unittest.mock import MagicMock, patch

import scene_vision
from scene_vision import MustShow, Verdict, VERIFIED, REJECTED, UNINSPECTED
import stock_media
from stock_media import Asset, STATE_VISION_VERIFIED, STATE_FALLBACK_UNVERIFIED
import visual_intelligence
from visual_intelligence import (
    FEASIBILITY_FILMABLE_COMMON,
    FEASIBILITY_FILMABLE_RARE,
    FEASIBILITY_SCIENTIFIC,
    FEASIBILITY_SPECULATIVE,
    FEASIBILITY_ABSTRACT,
    classify_visual_feasibility,
    VisualInterpretation,
)
import visual_fallback
from visual_fallback import (
    SOURCE_STOCK,
    SOURCE_REAL_SOURCE,
    SOURCE_AI_GENERATED,
    SOURCE_PROCEDURAL,
    STATE_GENERATED_UNVERIFIED,
    STATE_GENERATED_VERIFIED,
    STATE_REAL_SOURCE_VERIFIED,
    is_visual_fallback_enabled,
    is_real_source_enabled,
    is_ai_enabled,
    build_must_show_prompt,
    MockVisualGenerator,
    VisualGenerationSpec,
    resolve_visual_for_shot,
)
import job_budget
import render_trace


class DummyBeat:
    def __init__(self, visual_query="sun exploding in space", narration="The sun suddenly vanishes."):
        self.visual_query = visual_query
        self.narration = narration


# ---------------------------------------------------------------------------
# Test 1: Feature Gate Disabled by Default
# ---------------------------------------------------------------------------
def test_feature_gate_disabled_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("VISUAL_FALLBACK_ENGINE", raising=False)
    assert not is_visual_fallback_enabled()

    beat = DummyBeat()
    must_show = MustShow(subject="sun", action="disappearing", setting="space")
    interp = VisualInterpretation(
        query="sun disappearing",
        must_show=must_show,
        visual_feasibility=FEASIBILITY_SCIENTIFIC,
    )

    result = resolve_visual_for_shot(
        span=3.0,
        beat=beat,
        shot_index=0,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path),
        out_dir=str(tmp_path),
        log=lambda s: None,
        stock_result=None,
    )
    # Feature gate disabled -> stops immediately at procedural fallback
    assert result.source_type == SOURCE_PROCEDURAL
    assert result.status == "FAILED"
    assert SOURCE_REAL_SOURCE not in result.attempts
    assert SOURCE_AI_GENERATED not in result.attempts


# ---------------------------------------------------------------------------
# Test 2: Feature Gate Enabled
# ---------------------------------------------------------------------------
def test_feature_gate_enabled(monkeypatch):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    assert is_visual_fallback_enabled()
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "1")
    assert is_visual_fallback_enabled()
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "false")
    assert not is_visual_fallback_enabled()


# ---------------------------------------------------------------------------
# Test 3: Feasibility Classification
# ---------------------------------------------------------------------------
def test_feasibility_classification():
    # Scientific / Speculative
    ms_sun = MustShow(subject="sun exploding", action="expanding into supernova", setting="outer space")
    f_sun = classify_visual_feasibility(ms_sun, "sun supernova in space")
    assert f_sun in {FEASIBILITY_SPECULATIVE, FEASIBILITY_SCIENTIFIC}

    # Common filmable
    ms_city = MustShow(subject="city cars", action="driving in traffic", setting="urban street")
    f_city = classify_visual_feasibility(ms_city, "city street traffic")
    assert f_city == FEASIBILITY_FILMABLE_COMMON

    # Abstract
    ms_math = MustShow(subject="pure concept of time", action="flowing metaphysical concept", setting="dimension")
    f_math = classify_visual_feasibility(ms_math, "concept of time passing abstract")
    assert f_math == FEASIBILITY_ABSTRACT

    # Rare filmable
    ms_vent = MustShow(subject="hydrothermal vent", action="black smoker spewing mineral water", setting="deep ocean abyssal trench")
    f_vent = classify_visual_feasibility(ms_vent, "deep sea hydrothermal vent")
    assert f_vent in {FEASIBILITY_FILMABLE_RARE, FEASIBILITY_SCIENTIFIC}


# ---------------------------------------------------------------------------
# Test 4: Stock First Priority
# ---------------------------------------------------------------------------
def test_stock_first_priority(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_REAL_SOURCE_ENABLED", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    beat = DummyBeat()
    must_show = MustShow(subject="Earth", action="floating", setting="space")
    interp = VisualInterpretation(
        query="earth space",
        must_show=must_show,
        visual_feasibility=FEASIBILITY_SCIENTIFIC,
    )

    fake_stock = (
        "/fake/earth.mp4",
        {
            "provider": "pixabay",
            "asset_id": "24072",
            "query": "earth space",
            "verified": True,
            "candidateState": STATE_VISION_VERIFIED,
            "verificationStatus": "verified",
            "verdict_obj": Verdict(state=VERIFIED, confidence=0.95),
        },
        "cache",
    )

    real_source_mock = MagicMock()
    monkeypatch.setattr(visual_fallback, "search_real_sources", real_source_mock)

    result = resolve_visual_for_shot(
        span=3.0,
        beat=beat,
        shot_index=0,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path),
        out_dir=str(tmp_path),
        log=lambda s: None,
        stock_result=fake_stock,
    )

    assert result.source_type == SOURCE_STOCK
    assert result.status == "VERIFIED"
    assert result.path == "/fake/earth.mp4"
    # Real source and AI should NEVER be called when stock is verified
    real_source_mock.assert_not_called()
    assert result.attempts == [SOURCE_STOCK]


# ---------------------------------------------------------------------------
# Test 5: Real Source Escalation on Scientific Shot
# ---------------------------------------------------------------------------
def test_real_source_escalation_on_scientific(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_REAL_SOURCE_ENABLED", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "false")

    beat = DummyBeat()
    must_show = MustShow(subject="sun coronal loop", action="erupting plasma", setting="solar surface")
    interp = VisualInterpretation(
        query="sun flare",
        must_show=must_show,
        visual_feasibility=FEASIBILITY_SCIENTIFIC,
    )

    # Mock real-source search returning 1 NASA asset
    fake_asset = Asset(
        provider="nasa",
        media_type="image",
        asset_id="nasa-flare-1",
        title="Solar Flare",
        source_url="https://images.nasa.gov/1",
        download_url="https://images.nasa.gov/1.jpg",
        author="NASA",
        license="Public Domain",
        attribution_url="https://images.nasa.gov/1",
        duration=0.0,
    )
    monkeypatch.setattr(visual_fallback, "search_real_sources", lambda q, m, c: [fake_asset])
    monkeypatch.setattr(stock_media, "download_cached", lambda a, q, c: ("/fake/flare.jpg", {"query": q}))
    monkeypatch.setattr(visual_fallback, "convert_image_to_video", lambda i, d, o: "/fake/flare.mp4")
    # Verify Gemini Vision verifies this real-source candidate
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kwargs: Verdict(state=VERIFIED, confidence=0.92))

    result = resolve_visual_for_shot(
        span=3.0,
        beat=beat,
        shot_index=0,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path),
        out_dir=str(tmp_path),
        log=lambda s: None,
        stock_result=None,
    )

    assert result.source_type == SOURCE_REAL_SOURCE
    assert result.status == "VERIFIED"
    assert result.provenance["candidateState"] == STATE_REAL_SOURCE_VERIFIED
    assert result.provenance["provider"] == "nasa"


# ---------------------------------------------------------------------------
# Test 6: Real Source Gemini Verification
# ---------------------------------------------------------------------------
def test_real_source_gemini_verification(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_REAL_SOURCE_ENABLED", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "false")

    beat = DummyBeat()
    must_show = MustShow(subject="black hole", action="accreting gas", setting="deep space")
    interp = VisualInterpretation(
        query="black hole accretion",
        must_show=must_show,
        visual_feasibility=FEASIBILITY_SCIENTIFIC,
    )

    fake_asset = Asset(
        provider="nasa",
        media_type="image",
        asset_id="nasa-bh-1",
        title="Black Hole Artist Concept",
        source_url="https://images.nasa.gov/bh",
        download_url="https://images.nasa.gov/bh.jpg",
        author="NASA",
        license="Public Domain",
        attribution_url="https://images.nasa.gov/bh",
        duration=0.0,
    )
    monkeypatch.setattr(visual_fallback, "search_real_sources", lambda q, m, c: [fake_asset])
    monkeypatch.setattr(stock_media, "download_cached", lambda a, q, c: ("/fake/bh.jpg", {"query": q}))
    monkeypatch.setattr(visual_fallback, "convert_image_to_video", lambda i, d, o: "/fake/bh.mp4")
    # Gemini Vision REJECTS this candidate
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kwargs: Verdict(state=REJECTED, reason="unrelated satellite visible"))

    result = resolve_visual_for_shot(
        span=3.0,
        beat=beat,
        shot_index=0,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path),
        out_dir=str(tmp_path),
        log=lambda s: None,
        stock_result=None,
    )

    # Real source rejected, AI disabled -> falls back to procedural card
    assert result.source_type == SOURCE_PROCEDURAL
    assert result.status == "FAILED"


# ---------------------------------------------------------------------------
# Test 7: AI Prompt Grounding in MustShow
# ---------------------------------------------------------------------------
def test_ai_prompt_grounding_in_must_show():
    must_show = MustShow(
        subject="Earth freezing into ice",
        action="subzero blizzard sweeping oceans",
        setting="frozen planet from orbit",
        relationship="ice creeping from poles to equator",
        forbidden=["sunlight", "warm colors", "text", "spacecraft"],
    )

    prompt = build_must_show_prompt(
        must_show,
        evidence_type="DIRECT",
        narration="Within days, temperatures plunge and ice locks the world.",
        feedback_rejection="do not show molten lava"
    )

    assert "Subject: Earth freezing into ice." in prompt
    assert "Action: subzero blizzard sweeping oceans." in prompt
    assert "Setting: frozen planet from orbit." in prompt
    assert "Relationship: ice creeping from poles to equator." in prompt
    assert "Strictly forbidden:" in prompt
    assert "sunlight" in prompt
    assert "Correction from previous attempt: do NOT show do not show molten lava." in prompt
    assert "Vertical 9:16" in prompt


# ---------------------------------------------------------------------------
# Test 8: AI Generation Requires Gemini Verification
# ---------------------------------------------------------------------------
def test_ai_generation_requires_gemini_verification(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_REAL_SOURCE_ENABLED", "false")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    beat = DummyBeat()
    must_show = MustShow(subject="frozen ocean", action="waves frozen solid", setting="arctic coastline")
    interp = VisualInterpretation(
        query="frozen ocean waves",
        must_show=must_show,
        visual_feasibility=FEASIBILITY_SPECULATIVE,
    )

    # Mock generator returning a dummy path
    fake_gen_path = str(tmp_path / "ai_gen_0_1.mp4")
    with open(fake_gen_path, "wb") as f:
        f.write(b"fake video")

    generator = MockVisualGenerator(generate_fn=lambda spec: (fake_gen_path, {"asset_id": "gen-1", "provider": "mock"}))

    # Test when Gemini Vision verifies:
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kwargs: Verdict(state=VERIFIED, confidence=0.88))

    result = resolve_visual_for_shot(
        span=3.0,
        beat=beat,
        shot_index=0,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path),
        out_dir=str(tmp_path),
        log=lambda s: None,
        generator=generator,
        stock_result=None,
    )

    assert result.source_type == SOURCE_AI_GENERATED
    assert result.status == "VERIFIED"
    assert result.provenance["candidateState"] == STATE_GENERATED_VERIFIED


# ---------------------------------------------------------------------------
# Test 9: AI Rejection Triggers Guided Retry
# ---------------------------------------------------------------------------
def test_ai_rejection_triggers_guided_retry(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_REAL_SOURCE_ENABLED", "false")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")
    monkeypatch.setenv("VISUAL_AI_MAX_ATTEMPTS", "2")

    beat = DummyBeat()
    must_show = MustShow(subject="rogue Earth", action="drifting in dark void", setting="deep space")
    interp = VisualInterpretation(
        query="rogue earth deep space",
        must_show=must_show,
        visual_feasibility=FEASIBILITY_SPECULATIVE,
    )

    call_count = {"calls": 0}

    def mock_generate(spec):
        call_count["calls"] += 1
        fake_path = str(tmp_path / f"ai_gen_{spec.attempt_index}.mp4")
        with open(fake_path, "wb") as f:
            f.write(b"fake video")
        return fake_path, {"asset_id": f"gen-{spec.attempt_index}", "provider": "mock"}

    generator = MockVisualGenerator(generate_fn=mock_generate)

    # Attempt 1 is rejected, Attempt 2 is verified
    def mock_verify(p, m, c, **kwargs):
        if p.endswith("_1.mp4"):
            return Verdict(state=REJECTED, reason="showed green trees on Earth")
        return Verdict(state=VERIFIED, confidence=0.91)

    monkeypatch.setattr(scene_vision, "verify", mock_verify)

    result = resolve_visual_for_shot(
        span=3.0,
        beat=beat,
        shot_index=0,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path),
        out_dir=str(tmp_path),
        log=lambda s: None,
        generator=generator,
        stock_result=None,
    )

    assert call_count["calls"] == 2
    assert result.source_type == SOURCE_AI_GENERATED
    assert result.status == "VERIFIED"
    assert "attempt_2" in result.reason
    # Check that attempt 2 received feedback from attempt 1
    assert "showed green trees on Earth" in generator.calls[1].feedback_rejection


# ---------------------------------------------------------------------------
# Test 10: AI Per-Shot Budget Ceiling
# ---------------------------------------------------------------------------
def test_ai_per_shot_budget_ceiling(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_REAL_SOURCE_ENABLED", "false")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")
    monkeypatch.setenv("VISUAL_AI_MAX_ATTEMPTS", "2")

    beat = DummyBeat()
    must_show = MustShow(subject="alien star", action="nova", setting="space")
    interp = VisualInterpretation(
        query="nova",
        must_show=must_show,
        visual_feasibility=FEASIBILITY_SPECULATIVE,
    )

    call_count = {"calls": 0}

    def mock_generate(spec):
        call_count["calls"] += 1
        fake_path = str(tmp_path / f"ai_gen_{spec.attempt_index}.mp4")
        with open(fake_path, "wb") as f:
            f.write(b"fake video")
        return fake_path, {"asset_id": f"gen-{spec.attempt_index}", "provider": "mock"}

    generator = MockVisualGenerator(generate_fn=mock_generate)
    # Both attempts rejected
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kwargs: Verdict(state=REJECTED, reason="unrelated content"))

    result = resolve_visual_for_shot(
        span=3.0,
        beat=beat,
        shot_index=0,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path),
        out_dir=str(tmp_path),
        log=lambda s: None,
        generator=generator,
        stock_result=None,
    )

    # Strictly bounded to 2 attempts
    assert call_count["calls"] == 2
    # Escalates to safe procedural card
    assert result.source_type == SOURCE_PROCEDURAL
    assert result.status == "FAILED"


# ---------------------------------------------------------------------------
# Test 11: AI Job Budget Ceiling
# ---------------------------------------------------------------------------
def test_ai_job_budget_ceiling(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_REAL_SOURCE_ENABLED", "false")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")
    monkeypatch.setenv("VISUAL_AI_MAX_SHOTS_PER_JOB", "1")

    budget = job_budget.JobBudget(max_vision_calls=10)
    budget.max_ai_shots_per_job = 1
    budget.note_ai_shot()  # Already spent 1 AI shot

    assert not budget.can_generate_ai()

    beat = DummyBeat()
    must_show = MustShow(subject="frozen atmosphere", action="snowing nitrogen", setting="dark landscape")
    interp = VisualInterpretation(
        query="nitrogen snow",
        must_show=must_show,
        visual_feasibility=FEASIBILITY_SPECULATIVE,
    )

    generator = MockVisualGenerator()

    result = resolve_visual_for_shot(
        span=3.0,
        beat=beat,
        shot_index=1,
        beat_index=1,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path),
        out_dir=str(tmp_path),
        log=lambda s: None,
        budget=budget,
        generator=generator,
        stock_result=None,
    )

    # Job budget exhausted -> AI generation is skipped, safe procedural card used
    assert len(generator.calls) == 0
    assert result.source_type == SOURCE_PROCEDURAL
    assert result.status == "FAILED"


# ---------------------------------------------------------------------------
# Test 12: Zero Unverified Media Rendered
# ---------------------------------------------------------------------------
def test_zero_unverified_media_rendered(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_REAL_SOURCE_ENABLED", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    beat = DummyBeat()
    must_show = MustShow(subject="unknown phenomenon", action="mystery", setting="void")
    interp = VisualInterpretation(
        query="void",
        must_show=must_show,
        visual_feasibility=FEASIBILITY_SPECULATIVE,
    )

    # Return uninspected verdict
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kwargs: scene_vision.uninspected(scene_vision.BUDGET_EXHAUSTED, "exhausted"))
    monkeypatch.setattr(visual_fallback, "search_real_sources", lambda q, m, c: [])

    generator = MockVisualGenerator()

    result = resolve_visual_for_shot(
        span=3.0,
        beat=beat,
        shot_index=0,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path),
        out_dir=str(tmp_path),
        log=lambda s: None,
        generator=generator,
        stock_result=None,
    )

    # Must NEVER return status == VERIFIED for uninspected or rejected media
    assert result.status != "VERIFIED"
    assert result.source_type == SOURCE_PROCEDURAL


# ---------------------------------------------------------------------------
# Test 13: Deduplication Tracking
# ---------------------------------------------------------------------------
def test_deduplication_tracking(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_REAL_SOURCE_ENABLED", "true")

    beat = DummyBeat()
    must_show = MustShow(subject="sun spot", action="churning", setting="solar surface")
    interp = VisualInterpretation(
        query="sun spot",
        must_show=must_show,
        visual_feasibility=FEASIBILITY_SCIENTIFIC,
    )

    fake_asset = Asset(
        provider="nasa",
        media_type="image",
        asset_id="nasa-spot-1",
        title="Sunspot",
        source_url="https://images.nasa.gov/spot",
        download_url="https://images.nasa.gov/spot.jpg",
        author="NASA",
        license="Public Domain",
        attribution_url="https://images.nasa.gov/spot",
        duration=0.0,
    )
    monkeypatch.setattr(visual_fallback, "search_real_sources", lambda q, m, c: [fake_asset])
    monkeypatch.setattr(stock_media, "download_cached", lambda a, q, c: ("/fake/spot.jpg", {"query": q}))
    monkeypatch.setattr(visual_fallback, "convert_image_to_video", lambda i, d, o: "/fake/spot.mp4")
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kwargs: Verdict(state=VERIFIED, confidence=0.95))

    used = set()
    result = resolve_visual_for_shot(
        span=3.0,
        beat=beat,
        shot_index=0,
        beat_index=0,
        chosen_interp=interp,
        used=used,
        cache_dir=str(tmp_path),
        out_dir=str(tmp_path),
        log=lambda s: None,
        stock_result=None,
    )

    assert result.status == "VERIFIED"
    # Asset is recorded in `used`
    assert "nasa:nasa-spot-1" in used

    # A subsequent shot attempting to use the same asset should skip it
    result2 = resolve_visual_for_shot(
        span=3.0,
        beat=beat,
        shot_index=1,
        beat_index=0,
        chosen_interp=interp,
        used=used,
        cache_dir=str(tmp_path),
        out_dir=str(tmp_path),
        log=lambda s: None,
        stock_result=None,
    )
    # Since only 1 asset existed and it was already in `used`, it skips to procedural
    assert result2.source_type == SOURCE_PROCEDURAL


# ---------------------------------------------------------------------------
# Test 14: Backward Compatibility Fallback Card
# ---------------------------------------------------------------------------
def test_backward_compatibility_fallback_card(tmp_path):
    beat = DummyBeat()
    card_path = str(tmp_path / "card_00_0.mp4")
    res = visual_fallback._procedural_fallback_result(
        beat=beat,
        span=3.0,
        beat_index=0,
        shot_index=0,
        card_path=card_path,
        failure_cat="TRUE_STOCK_SCARCITY",
        attempts=[SOURCE_STOCK, SOURCE_PROCEDURAL],
        diagnostics={"failure_category": "TRUE_STOCK_SCARCITY"}
    )

    assert res.source_type == SOURCE_PROCEDURAL
    assert res.status == "FAILED"
    assert res.path == card_path
    assert res.provenance["candidateState"] == stock_media.STATE_FALLBACK_UNVERIFIED
    assert res.provenance["fallback_reason"] == "true_stock_scarcity"
    assert res.provenance["verified"] is False
    assert res.provenance["fallback"] is True
    assert res.provenance["verificationStatus"] == "fallback_unverified"
    assert res.provenance["needsReview"] is True
    assert res.provenance["provenance_state"] == visual_fallback.PROCEDURAL_UNVERIFIED
    assert os.path.exists(card_path)


def test_procedural_fallback_is_review_required_end_to_end(tmp_path, monkeypatch):
    """A generated card is renderable media, never verified scene evidence."""
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    beat = DummyBeat()
    interp = VisualInterpretation(
        query="sun disappearing",
        must_show=MustShow(subject="sun", action="disappearing", setting="space"),
        visual_feasibility=FEASIBILITY_SCIENTIFIC,
    )
    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0,
        chosen_interp=interp, used=set(), cache_dir=str(tmp_path),
        out_dir=str(tmp_path), log=lambda _: None, stock_result=None,
    )
    credit = {**result.provenance, "beat": 1, "shot": 1}
    import faceless_service
    import export_gate
    unresolved = faceless_service._unresolved_scene_metadata([credit])
    export_meta = {
        "attribution": [credit],
        "unresolvedScenes": unresolved,
        "needsSceneReview": bool(unresolved),
    }
    assert result.status == "FAILED"
    assert credit["needsReview"] is True
    assert len(export_meta["unresolvedScenes"]) == 1
    assert export_meta["unresolvedScenes"][0]["status"] == "fallback_unverified"
    assert export_gate.state(export_meta) == export_gate.NEEDS_REVIEW


def test_one_shot_safety_guard_keeps_unverified_card_review_required(
        tmp_path, monkeypatch):
    import faceless_local

    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setattr(stock_media, "fetch", lambda *args, **kwargs: None)
    invalid = visual_fallback.VisualFallbackResult(
        source_type=SOURCE_PROCEDURAL,
        status="FAILED",
        path=None,
        provenance={"provenance_state": "generated_unverified"},
        verification=scene_vision.uninspected(scene_vision.PROVIDER_FAILURE, "test"),
    )
    monkeypatch.setattr(visual_fallback, "resolve_visual_for_shot",
                        lambda *args, **kwargs: invalid)
    beat = DummyBeat()
    result = faceless_local._one_shot(
        beat, 3.0, ["sun disappearing"], set(), str(tmp_path), 0, 0, 1,
        lambda _: None, chosen_interp=VisualInterpretation(
            query="sun disappearing",
            must_show=MustShow(subject="sun", action="disappearing", setting="space"),
            visual_feasibility=FEASIBILITY_SCIENTIFIC),
    )
    credit = result["provenance"]
    assert credit["verified"] is False
    assert credit["fallback"] is True
    assert credit["verificationStatus"] == "fallback_unverified"
    assert credit["needsReview"] is True
