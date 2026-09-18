"""tests/test_cloudflare_ai_visual.py — Comprehensive Unit Test Suite for Cloudflare Workers AI Visual Generator.

Covers all 18 requirements:
1. Cloudflare request construction
2. Authorization header
3. Missing API key
4. HTTP failure
5. Malformed response
6. Invalid image bytes
7. Valid image decoding
8. Artifact persistence
9. MustShow pass
10. MustShow rejection
11. Guided retry
12. Retry limit
13. AI shot budget
14. Vision budget
15. Renderer state guard
16. Provenance
17. Feature flag disabled
18. Feature flag enabled

All tests use mocked network responses so no live network calls occur in CI.
"""

import io
import json
import os
import urllib.error
import urllib.request
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

import job_budget
import render_trace
import scene_vision
import visual_fallback
import visual_intelligence


def _create_valid_image_bytes(format="JPEG", size=(100, 100), color="blue") -> bytes:
    """Helper to create valid raw image bytes."""
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format=format)
    return buf.getvalue()


def _make_mock_response(body_bytes: bytes, status: int = 200, content_type: str = "image/jpeg"):
    """Helper to create a mock HTTP response object."""
    resp = MagicMock()
    resp.__enter__.return_value = resp
    resp.status = status
    resp.headers = {"Content-Type": content_type}
    resp.read.return_value = body_bytes
    return resp


@pytest.fixture
def sample_must_show():
    return scene_vision.MustShow(
        subject="deep sea volcanic vent",
        action="black smoker chimney releasing hot mineral-rich fluid",
        setting="the pitch black bottom of the ocean",
        relationship="chimney attached to seafloor with plume rising upward",
        forbidden=["divers", "sky", "boats", "land volcano", "surface ocean"],
    )


@pytest.fixture
def sample_spec(sample_must_show, tmp_path):
    ai_spec = visual_intelligence.build_ai_visual_spec(
        must_show=sample_must_show,
        narration="In the ocean abyss, hydrothermal vents spew mineral clouds.",
    )
    return visual_fallback.VisualGenerationSpec(
        narration="In the ocean abyss, hydrothermal vents spew mineral clouds.",
        must_show=sample_must_show,
        ai_spec=ai_spec,
        evidence_type="DIRECT",
        duration=4.0,
        out_dir=str(tmp_path),
        shot_index=1,
        attempt_index=1,
    )


# ---------------------------------------------------------------------------
# Requirement 1: Cloudflare request construction
# ---------------------------------------------------------------------------
TEST_WORKER_URL = "https://image-worker.example.test/generate"


@pytest.fixture(autouse=True)
def _explicit_cloudflare_provider(monkeypatch):
    """Provider and endpoint are configuration, never inferred: every test
    here names them, the way a real deployment has to."""
    monkeypatch.setenv("VISUAL_AI_PROVIDER", "cloudflare")
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_URL", TEST_WORKER_URL)


def test_01_cloudflare_request_construction(sample_spec, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "test_cf_key_123")
    captured_requests = []

    def mock_urlopen(req, timeout=35.0):
        captured_requests.append(req)
        return _make_mock_response(_create_valid_image_bytes())

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)
    generator = visual_fallback.CloudflareAIVisualGenerator()
    path, meta = generator.generate(sample_spec)

    assert len(captured_requests) == 1
    req = captured_requests[0]
    assert req.method == "POST"
    assert req.full_url == TEST_WORKER_URL
    body = json.loads(req.data.decode("utf-8"))
    assert "prompt" in body
    prompt = body["prompt"]
    assert "deep sea volcanic vent" in prompt
    assert "black smoker chimney" in prompt
    assert "pitch black bottom of the ocean" in prompt


# ---------------------------------------------------------------------------
# Requirement 2: Authorization header
# ---------------------------------------------------------------------------
def test_02_cloudflare_authorization_header(sample_spec, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "secret_bearer_token_xyz")
    captured_requests = []

    def mock_urlopen(req, timeout=35.0):
        captured_requests.append(req)
        return _make_mock_response(_create_valid_image_bytes())

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)
    generator = visual_fallback.CloudflareAIVisualGenerator()
    generator.generate(sample_spec)

    assert len(captured_requests) == 1
    headers = captured_requests[0].headers
    assert headers.get("Authorization") == "Bearer secret_bearer_token_xyz"
    assert headers.get("Content-type") == "application/json"


# ---------------------------------------------------------------------------
# Requirement 3: Missing API key
# ---------------------------------------------------------------------------
def test_03_cloudflare_missing_api_key(sample_spec, monkeypatch):
    monkeypatch.delenv("CLOUDFLARE_IMAGE_API_KEY", raising=False)
    generator = visual_fallback.CloudflareAIVisualGenerator()
    path, meta = generator.generate(sample_spec)

    assert path is None
    assert meta["status"] == visual_fallback.STATUS_AI_DISABLED
    assert "CLOUDFLARE_IMAGE_API_KEY is not set" in meta["error"]


# ---------------------------------------------------------------------------
# Requirement 4: HTTP failure
# ---------------------------------------------------------------------------
def test_04_cloudflare_http_failure(sample_spec, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")

    def mock_urlopen(req, timeout=35.0):
        fp = io.BytesIO(b'{"error": "Internal Worker Error"}')
        raise urllib.error.HTTPError(
            req.full_url, 500, "Internal Server Error", {}, fp
        )

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)
    generator = visual_fallback.CloudflareAIVisualGenerator()
    path, meta = generator.generate(sample_spec)

    assert path is None
    assert meta["status"] == visual_fallback.STATUS_AI_FAILED
    assert "HTTP 500" in meta["error"]


# ---------------------------------------------------------------------------
# Requirement 5: Malformed response (non-image JSON error)
# ---------------------------------------------------------------------------
def test_05_cloudflare_malformed_response(sample_spec, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")

    def mock_urlopen(req, timeout=35.0):
        return _make_mock_response(b'{"error": "Rate limit reached", "status": 429}', content_type="application/json")

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)
    generator = visual_fallback.CloudflareAIVisualGenerator()
    path, meta = generator.generate(sample_spec)

    assert path is None
    assert meta["status"] in {visual_fallback.STATUS_AI_OUTPUT_INVALID, visual_fallback.STATUS_AI_FAILED}
    assert "Image decoding/validation failed" in meta["error"]


# ---------------------------------------------------------------------------
# Requirement 6: Invalid image bytes
# ---------------------------------------------------------------------------
def test_06_cloudflare_invalid_image_bytes(sample_spec, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")

    def mock_urlopen(req, timeout=35.0):
        return _make_mock_response(b"NOT_AN_IMAGE_RANDOM_CORRUPT_BYTES_XYZ")

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)
    generator = visual_fallback.CloudflareAIVisualGenerator()
    path, meta = generator.generate(sample_spec)

    assert path is None
    assert meta["status"] == visual_fallback.STATUS_AI_OUTPUT_INVALID
    assert "Image decoding/validation failed" in meta["error"]


# ---------------------------------------------------------------------------
# Requirement 7: Valid image decoding
# ---------------------------------------------------------------------------
def test_07_cloudflare_valid_image_decoding(sample_spec, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")
    valid_bytes = _create_valid_image_bytes(format="JPEG", size=(512, 512))

    def mock_urlopen(req, timeout=35.0):
        return _make_mock_response(valid_bytes)

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)
    generator = visual_fallback.CloudflareAIVisualGenerator()
    path, meta = generator.generate(sample_spec)

    assert path is not None
    assert os.path.exists(path)
    assert meta["status"] == visual_fallback.STATUS_AI_SUCCEEDED
    assert meta["dimensions"] == "512x512"


# ---------------------------------------------------------------------------
# Requirement 8: Artifact persistence
# ---------------------------------------------------------------------------
def test_08_cloudflare_artifact_persistence(sample_spec, monkeypatch, tmp_path):
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")
    debug_dir = tmp_path / "debug_sidecars"
    monkeypatch.setenv("AI_VISUAL_DEBUG_DIR", str(debug_dir))

    valid_bytes = _create_valid_image_bytes(format="PNG", size=(200, 200))

    def mock_urlopen(req, timeout=35.0):
        return _make_mock_response(valid_bytes, content_type="image/png")

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)
    generator = visual_fallback.CloudflareAIVisualGenerator()
    path, meta = generator.generate(sample_spec)

    assert os.path.exists(path)
    assert os.path.getsize(path) == len(valid_bytes)
    # Check sidecar JSON
    sidecar_path = debug_dir / f"ai_attempt_{sample_spec.shot_index}_{sample_spec.attempt_index}.json"
    assert sidecar_path.exists()
    with open(sidecar_path, "r", encoding="utf-8") as f:
        sidecar = json.load(f)
    assert sidecar["generation_status"] == visual_fallback.STATUS_AI_SUCCEEDED
    assert sidecar["generation_model"] == "cloudflare-workers-ai"


# ---------------------------------------------------------------------------
# Requirement 9: MustShow pass -> VERIFIED_AI
# ---------------------------------------------------------------------------
def test_09_cloudflare_must_show_pass(sample_spec, monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")

    # Mock generator returning valid image
    def mock_urlopen(req, timeout=35.0):
        return _make_mock_response(_create_valid_image_bytes())

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)

    # Mock Gemini Vision verifying the image
    pass_verdict = scene_vision.Verdict(
        state=scene_vision.VERIFIED,
        shows_subject=True,
        setting_ok=True,
        contradicts=False,
        confidence=0.92,
    )
    monkeypatch.setattr(scene_vision, "verify", lambda *args, **kwargs: pass_verdict)
    monkeypatch.setattr(visual_fallback, "convert_image_to_video", lambda src, dur, dst: dst)

    beat = MagicMock()
    beat.narration = "Hydrothermal vents"
    beat.visual_query = "deep sea vent"
    interp = visual_intelligence.VisualInterpretation(
        query="hydrothermal vent",
        must_show=sample_spec.must_show,
        evidence_type="DIRECT",
        concept="hydrothermal vent",
        rationale="deep ocean feature",
    )

    trace = render_trace.ShotTrace()
    res = visual_fallback.resolve_visual_for_shot(
        span=4.0,
        beat=beat,
        shot_index=1,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path / "cache"),
        out_dir=str(tmp_path / "out"),
        log=lambda msg: None,
        trace=trace,
        stock_result=(None, {}, "STOCK"),
        stock_diag={"failure_category": "TRUE_STOCK_SCARCITY"},
    )

    assert res.status == "VERIFIED"
    assert res.source_type == visual_fallback.SOURCE_AI_GENERATED
    assert res.provenance.get("provenance_state") == visual_fallback.VERIFIED_AI
    assert res.provenance.get("provider") == "cloudflare_workers_ai"
    assert res.provenance.get("source") == "cloudflare_worker"
    assert trace.ai_generation_verified is True
    assert trace.final_provenance == visual_fallback.VERIFIED_AI


# ---------------------------------------------------------------------------
# Requirement 10: MustShow rejection -> NOT VERIFIED_AI
# ---------------------------------------------------------------------------
def test_10_cloudflare_must_show_rejection(sample_spec, monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")
    monkeypatch.setenv("VISUAL_AI_MAX_ATTEMPTS", "1")  # only 1 attempt for test

    def mock_urlopen(req, timeout=35.0):
        return _make_mock_response(_create_valid_image_bytes())

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)

    # Vision rejects the image (e.g. shows sunny beach instead of deep sea)
    fail_verdict = scene_vision.Verdict(
        state=scene_vision.REJECTED,
        shows_subject=False,
        setting_ok=False,
        reason="Missing subject: image shows a sunny daylight beach, not hydrothermal vents on ocean floor",
    )
    monkeypatch.setattr(scene_vision, "verify", lambda *args, **kwargs: fail_verdict)
    monkeypatch.setattr(visual_fallback, "convert_image_to_video", lambda src, dur, dst: dst)

    beat = MagicMock()
    beat.narration = "Deep ocean vents"
    beat.visual_query = "hydrothermal vents"
    interp = visual_intelligence.VisualInterpretation(
        query="hydrothermal vent",
        must_show=sample_spec.must_show,
        evidence_type="DIRECT",
        concept="hydrothermal vent",
        rationale="deep ocean feature",
    )

    trace = render_trace.ShotTrace()
    res = visual_fallback.resolve_visual_for_shot(
        span=4.0,
        beat=beat,
        shot_index=1,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path / "cache"),
        out_dir=str(tmp_path / "out"),
        log=lambda msg: None,
        trace=trace,
        stock_result=(None, {}, "STOCK"),
        stock_diag={"failure_category": "TRUE_STOCK_SCARCITY"},
    )

    # Must NOT be VERIFIED_AI! Must escalate to procedural fallback
    assert res.source_type == visual_fallback.SOURCE_PROCEDURAL
    assert res.provenance.get("provenance_state") == visual_fallback.PROCEDURAL_UNVERIFIED
    assert res.provenance.get("needsReview") is True
    assert trace.ai_generation_verified is False
    assert trace.final_provenance == visual_fallback.PROCEDURAL_UNVERIFIED


# ---------------------------------------------------------------------------
# Requirement 11: Guided retry with rejection feedback
# ---------------------------------------------------------------------------
def test_11_cloudflare_guided_retry(sample_spec, monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")
    monkeypatch.setenv("VISUAL_AI_MAX_ATTEMPTS", "2")

    prompts_sent = []

    def mock_urlopen(req, timeout=35.0):
        body = json.loads(req.data.decode("utf-8"))
        prompts_sent.append(body["prompt"])
        return _make_mock_response(_create_valid_image_bytes())

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)

    # Attempt 1 rejected, Attempt 2 verified
    verdict1 = scene_vision.Verdict(
        state=scene_vision.REJECTED,
        shows_subject=False,
        reason="shows scuba diver near coral reef",
    )
    verdict2 = scene_vision.Verdict(
        state=scene_vision.VERIFIED,
        shows_subject=True,
        setting_ok=True,
        contradicts=False,
        confidence=0.95,
    )
    verdicts = [verdict1, verdict2]

    def mock_verify(*args, **kwargs):
        return verdicts.pop(0)

    monkeypatch.setattr(scene_vision, "verify", mock_verify)
    monkeypatch.setattr(visual_fallback, "convert_image_to_video", lambda src, dur, dst: dst)

    beat = MagicMock()
    beat.narration = "Hydrothermal vents"
    beat.visual_query = "hydrothermal vents"
    interp = visual_intelligence.VisualInterpretation(
        query="hydrothermal vent",
        must_show=sample_spec.must_show,
        evidence_type="DIRECT",
        concept="hydrothermal vent",
        rationale="deep ocean",
    )

    res = visual_fallback.resolve_visual_for_shot(
        span=4.0,
        beat=beat,
        shot_index=1,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path / "cache"),
        out_dir=str(tmp_path / "out"),
        log=lambda msg: None,
        stock_result=(None, {}, "STOCK"),
        stock_diag={"failure_category": "TRUE_STOCK_SCARCITY"},
    )

    assert res.status == "VERIFIED"
    assert len(prompts_sent) == 2
    # Second prompt must contain the feedback correction
    assert "do NOT show shows scuba diver near coral reef" in prompts_sent[1]


# ---------------------------------------------------------------------------
# Requirement 12: Retry limit
# ---------------------------------------------------------------------------
def test_12_cloudflare_retry_limit(sample_spec, monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "true")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")
    monkeypatch.setenv("VISUAL_AI_MAX_ATTEMPTS", "2")

    calls = 0

    def mock_urlopen(req, timeout=35.0):
        nonlocal calls
        calls += 1
        return _make_mock_response(_create_valid_image_bytes())

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)

    # Continually reject
    reject_verdict = scene_vision.Verdict(state=scene_vision.REJECTED, shows_subject=False)
    monkeypatch.setattr(scene_vision, "verify", lambda *args, **kwargs: reject_verdict)

    beat = MagicMock()
    beat.narration = "Hydrothermal vents"
    beat.visual_query = "hydrothermal vents"
    interp = visual_intelligence.VisualInterpretation(
        query="hydrothermal vent",
        must_show=sample_spec.must_show,
        evidence_type="DIRECT",
        concept="hydrothermal vent",
        rationale="deep ocean",
    )

    res = visual_fallback.resolve_visual_for_shot(
        span=4.0,
        beat=beat,
        shot_index=1,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path / "cache"),
        out_dir=str(tmp_path / "out"),
        log=lambda msg: None,
        stock_result=(None, {}, "STOCK"),
        stock_diag={"failure_category": "TRUE_STOCK_SCARCITY"},
    )

    # Exactly 2 attempts allowed, then fallback to procedural card
    assert calls == 2
    assert res.source_type == visual_fallback.SOURCE_PROCEDURAL


# ---------------------------------------------------------------------------
# Requirement 13: AI shot budget
# ---------------------------------------------------------------------------
def test_13_cloudflare_ai_shot_budget(sample_spec, monkeypatch, tmp_path):
    budget = job_budget.JobBudget(max_ai_shots_per_job=1)
    # Claim 1 shot
    assert budget.claim_ai_shot() is True
    # Second claim fails
    assert budget.claim_ai_shot() is False
    assert budget.can_generate_ai() is False


# ---------------------------------------------------------------------------
# Requirement 14: Vision budget
# ---------------------------------------------------------------------------
def test_14_cloudflare_vision_budget():
    budget = job_budget.JobBudget(max_vision_calls=2)
    assert budget.claim_vision_call() is True
    assert budget.claim_vision_call() is True
    # Ceiling reached
    assert budget.claim_vision_call() is False


# ---------------------------------------------------------------------------
# Requirement 15: Renderer state guard
# ---------------------------------------------------------------------------
def test_15_cloudflare_renderer_state_guard():
    # Only renderable states allowed
    assert "VERIFIED_AI" in visual_fallback.RENDERABLE_PROVENANCE_STATES
    assert "VERIFIED_STOCK" in visual_fallback.RENDERABLE_PROVENANCE_STATES
    assert "VERIFIED_REAL_SOURCE" in visual_fallback.RENDERABLE_PROVENANCE_STATES
    assert "VERIFIED_PROCEDURAL" in visual_fallback.RENDERABLE_PROVENANCE_STATES

    # Non-renderable states MUST NOT be in allowed set
    assert "AI_GENERATED" not in visual_fallback.RENDERABLE_PROVENANCE_STATES
    assert "AI_REJECTED" not in visual_fallback.RENDERABLE_PROVENANCE_STATES
    assert "UNVERIFIED" not in visual_fallback.RENDERABLE_PROVENANCE_STATES


# ---------------------------------------------------------------------------
# Requirement 16: Provenance metadata
# ---------------------------------------------------------------------------
def test_16_cloudflare_provenance_metadata(sample_spec, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")

    def mock_urlopen(req, timeout=35.0):
        return _make_mock_response(_create_valid_image_bytes())

    monkeypatch.setattr(urllib.request, "urlopen", mock_urlopen)
    generator = visual_fallback.CloudflareAIVisualGenerator()
    path, meta = generator.generate(sample_spec)

    prov = meta.get("provenance", {})
    assert prov.get("provider") == "cloudflare_workers_ai"
    assert prov.get("source") == "cloudflare_worker"
    assert prov.get("state") == visual_fallback.SOURCE_AI_GENERATED
    assert prov.get("attempt") == sample_spec.attempt_index
    assert prov.get("artifact_path") == path


# ---------------------------------------------------------------------------
# Requirement 17: Feature flag disabled
# ---------------------------------------------------------------------------
def test_17_cloudflare_feature_flag_disabled(sample_spec, monkeypatch, tmp_path):
    monkeypatch.setenv("VISUAL_FALLBACK_ENGINE", "false")
    monkeypatch.setenv("VISUAL_AI_ENABLED", "false")

    beat = MagicMock()
    beat.narration = "Deep ocean vents"
    beat.visual_query = "hydrothermal vents"
    interp = visual_intelligence.VisualInterpretation(
        query="hydrothermal vent",
        must_show=sample_spec.must_show,
        evidence_type="DIRECT",
        concept="hydrothermal vent",
        rationale="deep ocean",
    )

    res = visual_fallback.resolve_visual_for_shot(
        span=4.0,
        beat=beat,
        shot_index=1,
        beat_index=0,
        chosen_interp=interp,
        used=set(),
        cache_dir=str(tmp_path / "cache"),
        out_dir=str(tmp_path / "out"),
        log=lambda msg: None,
        stock_result=(None, {}, "STOCK"),
        stock_diag={"failure_category": "TRUE_STOCK_SCARCITY"},
    )

    # Immediately returns procedural fallback without attempting AI
    assert res.source_type == visual_fallback.SOURCE_PROCEDURAL
    assert res.provenance.get("provenance_state") == visual_fallback.PROCEDURAL_UNVERIFIED
    assert res.provenance.get("needsReview") is True


# --------------------------------------------------------------------------- #
# Requirement 18: Feature flag enabled
# ---------------------------------------------------------------------------
def test_18_cloudflare_feature_flag_enabled(sample_spec, monkeypatch):
    monkeypatch.setenv("VISUAL_AI_ENABLED", "true")
    assert visual_fallback.is_ai_enabled() is True
    monkeypatch.setenv("VISUAL_AI_ENABLED", "false")
    assert visual_fallback.is_ai_enabled() is False


# ---------------------------------------------------------------------------
# Explicit configuration: no committed endpoint, no selection by key presence
# ---------------------------------------------------------------------------
def test_no_endpoint_configured_fails_closed_without_a_request(sample_spec, monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")
    monkeypatch.delenv("CLOUDFLARE_IMAGE_API_URL", raising=False)
    calls = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: calls.append(a) or None)

    path, meta = visual_fallback.CloudflareAIVisualGenerator().generate(sample_spec)

    assert path is None
    assert meta["status"] == visual_fallback.STATUS_AI_DISABLED
    assert "CLOUDFLARE_IMAGE_API_URL is not set" in meta["error"]
    assert calls == []


def test_the_code_carries_no_worker_endpoint():
    import inspect
    source = inspect.getsource(visual_fallback)
    assert "workers.dev" not in source
    assert not hasattr(visual_fallback, "DEFAULT_CLOUDFLARE_IMAGE_URL")


def test_a_present_key_never_selects_a_provider(monkeypatch):
    monkeypatch.delenv("VISUAL_AI_PROVIDER", raising=False)
    monkeypatch.setenv("CLOUDFLARE_IMAGE_API_KEY", "key_abc")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini_key_abc")
    generator = visual_fallback.get_default_generator()
    assert isinstance(generator, visual_fallback.ProceduralSimulationGenerator)


def test_cloudflare_is_used_only_when_named(monkeypatch):
    monkeypatch.setenv("VISUAL_AI_PROVIDER", "cloudflare")
    assert isinstance(visual_fallback.get_default_generator(),
                      visual_fallback.CloudflareAIVisualGenerator)
