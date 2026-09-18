"""test_phase55_ai_rescue.py — Comprehensive Unit Tests for Phase 5.5 AI Visual Rescue.

Covers all 24 required test points:
 1. feature gate default
 2. legacy behavior preserved
 3. AI flag disabled
 4. MustShow -> AI visual specification
 5. prohibited elements included
 6. AI generation provider
 7. AI generation failure
 8. Vision verification PASS
 9. Vision verification FAIL
 10. subject mismatch rejection
 11. environment mismatch rejection
 12. relationship mismatch rejection
 13. guided retry
 14. retry limit
 15. AI shot budget
 16. Vision call budget
 17. concurrent budget protection
 18. AI deduplication
 19. provenance state
 20. renderer rejects unverified AI
 21. verified AI reaches renderer
 22. procedural fallback after AI failure
 23. render trace
 24. job summary metrics
"""

import os
import threading
import pytest
from dataclasses import dataclass

import job_budget
import render_trace
import scene_vision
from scene_vision import MustShow, Verdict, VERIFIED, REJECTED
import stock_media
from stock_media import Asset
import visual_fallback
from visual_fallback import (
    MockVisualGenerator,
    VisualGenerationSpec,
    resolve_visual_for_shot,
    SOURCE_STOCK,
    SOURCE_REAL_SOURCE,
    SOURCE_AI_GENERATED,
    SOURCE_PROCEDURAL,
    VERIFIED_STOCK,
    VERIFIED_REAL_SOURCE,
    VERIFIED_AI,
    VERIFIED_PROCEDURAL,
    RENDERABLE_PROVENANCE_STATES,
)
import visual_intelligence
from visual_intelligence import (
    FEASIBILITY_SPECULATIVE,
    FEASIBILITY_SCIENTIFIC,
    FEASIBILITY_FILMABLE_COMMON,
    VisualInterpretation,
    build_ai_visual_spec,
)


@dataclass
class DummyBeat:
    narration: str = "In the frozen void of space, the rogue planet drifts endlessly."
    visual_query: str = "rogue planet drifting deep space"

    def visual_queries(self, shot_index: int = 0) -> list[str]:
        return ["rogue planet drifting deep space"]



@pytest.fixture(autouse=True)
def mock_stock_fetch_default(monkeypatch):
    import stock_media
    monkeypatch.setattr(stock_media, "fetch", lambda *args, **kwargs: None)

# 1. Feature Gate Default

def test_01_feature_gate_default(monkeypatch):
    monkeypatch.delenv("VISUAL_AI_ENABLED", raising=False)
    assert not visual_fallback.is_ai_enabled()
    assert visual_fallback.max_ai_attempts_per_shot() == 2
    assert visual_fallback.max_ai_shots_per_job() == 8


# 2. Legacy Behavior Preserved when VISUAL_FALLBACK_ENGINE=false
def test_02_legacy_behavior_preserved(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "false")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    beat = DummyBeat()
    must_show = MustShow(subject="planet", action="drifting", setting="space")
    interp = VisualInterpretation(query="space", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, stock_result=None
    )
    assert result.source_type == SOURCE_PROCEDURAL
    assert result.status == "FAILED"
    assert result.provenance["provenance_state"] == visual_fallback.PROCEDURAL_UNVERIFIED
    assert result.provenance["needsReview"] is True


# 3. AI Flag Disabled
def test_03_ai_flag_disabled_allows_real_source_and_card(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_REAL_SOURCE_ENABLED", "false")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "false")

    generator_called = {"called": False}
    def mock_gen(spec):
        generator_called["called"] = True
        return None, {}

    generator = MockVisualGenerator(generate_fn=mock_gen)
    beat = DummyBeat()
    must_show = MustShow(subject="planet", action="drifting", setting="space")
    interp = VisualInterpretation(query="space", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert not generator_called["called"]
    assert result.source_type == SOURCE_PROCEDURAL


# 4. MustShow -> AI Visual Specification
def test_04_must_show_to_ai_visual_spec():
    must_show = MustShow(
        subject="Earth ejected from orbit",
        action="flying into deep interstellar space",
        setting="dark starless cosmos",
        relationship="Earth visibly receding from distant vanished Sun",
        forbidden=["spacecraft", "astronauts", "daylight"]
    )
    spec = build_ai_visual_spec(must_show, query="rogue earth", narration="Earth hurtles outward into darkness.")

    assert spec.subject == "Earth ejected from orbit"
    assert spec.action_or_state == "flying into deep interstellar space"
    assert spec.environment == "dark starless cosmos"
    assert spec.spatial_relationship == "Earth visibly receding from distant vanished Sun"
    assert "spacecraft" in spec.prohibited_elements
    assert "astronauts" in spec.prohibited_elements
    assert "daylight" in spec.prohibited_elements


# 5. Prohibited Elements Included in Prompt
def test_05_prohibited_elements_included():
    must_show = MustShow(
        subject="hydrothermal plume",
        action="glowing superheated mineral water spewing",
        setting="abyssal ocean floor",
        forbidden=["sunlight", "swimmers", "coral reef"]
    )
    spec = build_ai_visual_spec(must_show)
    prompt_str = spec.prompt()

    assert "MUST NOT CONTAIN:" in prompt_str
    assert "sunlight" in prompt_str
    assert "swimmers" in prompt_str
    assert "coral reef" in prompt_str
    assert "typography" in prompt_str


# 6. AI Generation Provider Dispatches Structured Spec
def test_06_ai_generation_provider_dispatch(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    captured_spec = []
    fake_path = str(tmp_path / "gen_clip.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    def mock_gen(spec):
        captured_spec.append(spec)
        return fake_path, {"asset_id": "ai-test-1", "provider": "mock", "generator": "Gemini"}

    generator = MockVisualGenerator(generate_fn=mock_gen)
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=VERIFIED, confidence=0.9))

    beat = DummyBeat()
    must_show = MustShow(subject="frozen ocean", action="thick ice forming", setting="polar night")
    interp = VisualInterpretation(query="frozen ocean", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert len(captured_spec) == 1
    assert captured_spec[0].must_show.subject == "frozen ocean"
    assert result.status == "VERIFIED"


# 7. AI Generation Failure
def test_07_ai_generation_failure_falls_back(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    generator = MockVisualGenerator(generate_fn=lambda spec: (None, {"error": "quota_exceeded"}))
    beat = DummyBeat()
    must_show = MustShow(subject="frozen ocean", action="ice", setting="polar")
    interp = VisualInterpretation(query="ice", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert result.source_type == SOURCE_PROCEDURAL
    assert result.status == "FAILED"


# 8. Vision Verification PASS
def test_08_vision_verification_pass(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    fake_path = str(tmp_path / "valid.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    generator = MockVisualGenerator(generate_fn=lambda s: (fake_path, {"asset_id": "ai-p1", "provider": "mock"}))
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=VERIFIED, confidence=0.95))

    beat = DummyBeat()
    must_show = MustShow(subject="deep space", action="cold stars", setting="void")
    interp = VisualInterpretation(query="space", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert result.status == "VERIFIED"
    assert result.provenance["provenance_state"] == VERIFIED_AI
    assert result.provenance["verification_confidence"] == 0.95


# 9. Vision Verification FAIL
def test_09_vision_verification_fail(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    fake_path = str(tmp_path / "fail.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    generator = MockVisualGenerator(generate_fn=lambda s: (fake_path, {"asset_id": "ai-f1", "provider": "mock"}))
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=REJECTED, reason="does not match requirement"))

    beat = DummyBeat()
    must_show = MustShow(subject="bacteria", action="swimming", setting="water")
    interp = VisualInterpretation(query="bacteria", must_show=must_show, visual_feasibility=FEASIBILITY_SCIENTIFIC)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert result.status == "FAILED"
    assert result.provenance["provenance_state"] == visual_fallback.PROCEDURAL_UNVERIFIED
    assert result.provenance["verified"] is False
    assert result.provenance["needsReview"] is True


# 10. Subject Mismatch Rejection
def test_10_subject_mismatch_rejection(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    fake_path = str(tmp_path / "shot.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    generator = MockVisualGenerator(generate_fn=lambda s: (fake_path, {"asset_id": "ai-sub", "provider": "mock"}))
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=REJECTED, shows_subject=False, reason="subject missing"))

    beat = DummyBeat()
    must_show = MustShow(subject="Earth", action="flying", setting="space")
    interp = VisualInterpretation(query="Earth space", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert result.status == "FAILED"


# 11. Environment Mismatch Rejection
def test_11_environment_mismatch_rejection(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    fake_path = str(tmp_path / "env.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    generator = MockVisualGenerator(generate_fn=lambda s: (fake_path, {"asset_id": "ai-env", "provider": "mock"}))
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=REJECTED, setting_ok=False, reason="setting mismatch: daylight city"))

    beat = DummyBeat()
    must_show = MustShow(subject="Earth", action="flying", setting="deep space void")
    interp = VisualInterpretation(query="Earth space", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert result.status == "FAILED"


# 12. Relationship Mismatch Rejection
def test_12_relationship_mismatch_rejection(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    fake_path = str(tmp_path / "rel.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    generator = MockVisualGenerator(generate_fn=lambda s: (fake_path, {"asset_id": "ai-rel", "provider": "mock"}))
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=REJECTED, contradicts=True, reason="Earth stationary, relationship absent"))

    beat = DummyBeat()
    must_show = MustShow(subject="Earth", action="moving away", setting="space", relationship="moving away from sun")
    interp = VisualInterpretation(query="Earth space", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert result.status == "FAILED"


# 13. Guided Retry Receives Prior Rejection
def test_13_guided_retry(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")
    monkeypatch.setenv("VISUAL_AI_MAX_ATTEMPTS", "2")

    calls = []
    def mock_gen(spec):
        calls.append(spec)
        fake_path = str(tmp_path / f"ai_gen_{spec.attempt_index}.mp4")
        with open(fake_path, "wb") as f:
            f.write(b"video data")
        return fake_path, {"asset_id": f"ai-gr-{spec.attempt_index}", "provider": "mock"}

    generator = MockVisualGenerator(generate_fn=mock_gen)

    def mock_ver(p, m, c, **kw):
        if "_1.mp4" in p:
            return Verdict(state=REJECTED, reason="missing visible outward trajectory")
        return Verdict(state=VERIFIED, confidence=0.92)

    monkeypatch.setattr(scene_vision, "verify", mock_ver)

    beat = DummyBeat()
    must_show = MustShow(subject="Earth", action="hurtling", setting="space")
    interp = VisualInterpretation(query="Earth space", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert len(calls) == 2
    assert "missing visible outward trajectory" in calls[1].feedback_rejection
    assert result.status == "VERIFIED"


# 14. Retry Limit: Maximum 2 Attempts
def test_14_retry_limit(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")
    monkeypatch.setenv("VISUAL_AI_MAX_ATTEMPTS", "2")

    calls = []
    def mock_gen(spec):
        calls.append(spec)
        fake_path = str(tmp_path / f"ai_gen_{spec.attempt_index}.mp4")
        with open(fake_path, "wb") as f:
            f.write(b"video data")
        return fake_path, {"asset_id": f"ai-rl-{spec.attempt_index}", "provider": "mock"}

    generator = MockVisualGenerator(generate_fn=mock_gen)
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=REJECTED, reason="fail"))

    beat = DummyBeat()
    must_show = MustShow(subject="Earth", action="hurtling", setting="space")
    interp = VisualInterpretation(query="Earth space", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert len(calls) == 2
    assert result.status == "FAILED"


# 15. AI Shot Budget Ceiling
def test_15_ai_shot_budget_ceiling(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    budget = job_budget.JobBudget(max_ai_shots_per_job=1, max_vision_calls=10)
    assert budget.claim_ai_shot()  # spend 1
    assert not budget.can_generate_ai()

    generator_called = {"called": False}
    def mock_gen(spec):
        generator_called["called"] = True
        return None, {}

    generator = MockVisualGenerator(generate_fn=mock_gen)
    beat = DummyBeat()
    must_show = MustShow(subject="Earth", action="hurtling", setting="space")
    interp = VisualInterpretation(query="Earth space", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, budget=budget, generator=generator, stock_result=None
    )
    assert not generator_called["called"]
    assert result.source_type == SOURCE_PROCEDURAL


# 16. Vision Call Budget Ceiling
def test_16_vision_call_budget_ceiling(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    budget = job_budget.JobBudget(max_vision_calls=2)
    budget.note_vision(2)  # spend 2
    assert not budget.can_inspect()

    fake_path = str(tmp_path / "test.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    generator = MockVisualGenerator(generate_fn=lambda s: (fake_path, {"asset_id": "gen", "provider": "mock"}))
    vision_called = {"called": False}
    def mock_ver(p, m, c, **kw):
        vision_called["called"] = True
        return Verdict(state=VERIFIED)

    monkeypatch.setattr(scene_vision, "verify", mock_ver)

    beat = DummyBeat()
    must_show = MustShow(subject="Earth", action="hurtling", setting="space")
    interp = VisualInterpretation(query="Earth space", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    result = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, budget=budget, generator=generator, stock_result=None
    )
    assert not vision_called["called"]
    assert result.status == "FAILED"


# 17. Concurrent Budget Protection
def test_17_concurrent_budget_protection():
    budget = job_budget.JobBudget(max_vision_calls=10)
    successful_claims = []

    def worker():
        for _ in range(5):
            if budget.claim_vision_call():
                successful_claims.append(1)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(successful_claims) == 10
    assert budget.vision_calls == 10
    assert not budget.can_inspect()


# 18. AI Deduplication
def test_18_ai_deduplication(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    used = set()
    fake_path = str(tmp_path / "dedup.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    generator = MockVisualGenerator(generate_fn=lambda s: (fake_path, {"asset_id": "ai-1", "prompt_hash": "hash123", "provider": "mock"}))
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=VERIFIED))

    beat = DummyBeat()
    must_show = MustShow(subject="Earth", action="hurtling", setting="space")
    interp = VisualInterpretation(query="Earth space", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    # Shot 1 verifies and enters used
    res1 = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=used, cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert res1.status == "VERIFIED"
    assert "ai:hash123" in used

    # Shot 2 with duplicate hash triggers retry or deduplication protection
    res2 = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=1, beat_index=0, chosen_interp=interp,
        used=used, cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    # The duplicate prompt hash was rejected
    assert res2.status == "FAILED"


# 19. Provenance State Tagging
def test_19_provenance_state_tagging(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    fake_path = str(tmp_path / "prov.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    generator = MockVisualGenerator(generate_fn=lambda s: (fake_path, {"asset_id": "ai-prov", "provider": "google-genai", "generator": "Gemini"}))
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=VERIFIED, confidence=0.9))

    beat = DummyBeat()
    must_show = MustShow(subject="planet", action="void", setting="space")
    interp = VisualInterpretation(query="planet", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    res = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert res.provenance["provenance_state"] == VERIFIED_AI
    assert res.provenance["verification_state"] == VERIFIED_AI
    assert res.provenance["motion_type"] == "PROCEDURAL"
    assert res.provenance["generator"] == "Gemini"


# 20. Renderer Rejects Unverified AI
def test_20_renderer_rejects_unverified_ai():
    # If provenance_state is unverified or invalid, it is not in RENDERABLE_PROVENANCE_STATES
    unverified_prov = {"provenance_state": "generated_unverified", "verification_state": "unverified"}
    assert unverified_prov["provenance_state"] not in RENDERABLE_PROVENANCE_STATES
    assert VERIFIED_AI in RENDERABLE_PROVENANCE_STATES
    assert VERIFIED_STOCK in RENDERABLE_PROVENANCE_STATES
    assert VERIFIED_REAL_SOURCE in RENDERABLE_PROVENANCE_STATES
    assert VERIFIED_PROCEDURAL in RENDERABLE_PROVENANCE_STATES
    assert visual_fallback.PROCEDURAL_UNVERIFIED in visual_fallback.PLACEHOLDER_PROVENANCE_STATES


# 21. Verified AI Reaches Renderer
def test_21_verified_ai_reaches_renderer(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    fake_path = str(tmp_path / "valid_render.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    generator = MockVisualGenerator(generate_fn=lambda s: (fake_path, {"asset_id": "ai-r", "provider": "mock"}))
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=VERIFIED))

    beat = DummyBeat()
    must_show = MustShow(subject="star", action="burn", setting="space")
    interp = VisualInterpretation(query="star", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    res = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert res.status == "VERIFIED"
    assert res.provenance["provenance_state"] in RENDERABLE_PROVENANCE_STATES


# 22. Procedural Fallback After AI Failure
def test_22_procedural_fallback_after_ai_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    fake_path = str(tmp_path / "fail_card.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    generator = MockVisualGenerator(generate_fn=lambda s: (fake_path, {"asset_id": "ai-fail", "provider": "mock"}))
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=REJECTED, reason="totally wrong"))

    beat = DummyBeat()
    must_show = MustShow(subject="star", action="burn", setting="space")
    interp = VisualInterpretation(query="star", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    res = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None
    )
    assert res.status == "FAILED"
    assert res.provenance["provenance_state"] == visual_fallback.PROCEDURAL_UNVERIFIED
    assert res.provenance["verified"] is False
    assert res.provenance["needsReview"] is True


# 23. Render Trace Instrumentation
def test_23_render_trace_instrumentation(monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")

    trace = render_trace.ShotTrace(beat=1, shot=1)
    fake_path = str(tmp_path / "trace.mp4")
    with open(fake_path, "wb") as f:
        f.write(b"video data")

    generator = MockVisualGenerator(generate_fn=lambda s: (fake_path, {"asset_id": "ai-tr", "provider": "mock"}))
    monkeypatch.setattr(scene_vision, "verify", lambda p, m, c, **kw: Verdict(state=VERIFIED))

    beat = DummyBeat()
    must_show = MustShow(subject="planet", action="drifting", setting="space")
    interp = VisualInterpretation(query="planet", must_show=must_show, visual_feasibility=FEASIBILITY_SPECULATIVE)

    res = resolve_visual_for_shot(
        span=3.0, beat=beat, shot_index=0, beat_index=0, chosen_interp=interp,
        used=set(), cache_dir=str(tmp_path), out_dir=str(tmp_path),
        log=lambda s: None, generator=generator, stock_result=None, trace=trace
    )
    assert trace.ai_generation_attempted
    assert trace.ai_generation_verified
    assert trace.ai_generation_success
    assert trace.ai_verification_result == "PASS"
    assert trace.final_provenance == VERIFIED_AI


# 24. Job Summary Metrics
def test_24_job_summary_metrics():
    t1 = render_trace.ShotTrace(beat=1, shot=1, verification_status="verified", stock_verified=True)
    t2 = render_trace.ShotTrace(beat=1, shot=2, verification_status="verified", ai_generation_verified=True)
    t3 = render_trace.ShotTrace(beat=1, shot=3, verification_status="fallback_unverified", final_source="PROCEDURAL")

    summary = render_trace.summarise([t1, t2, t3])
    assert summary.shots == 3
    assert summary.verified == 2
    assert summary.stock_verified_count == 1
    assert summary.ai_verified_count == 1
    assert summary.procedural_count == 1
    assert summary.useful_visual_coverage == 0.667
