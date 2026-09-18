"""visual_fallback.py — Visual Fallback Engine (Phase 5.4 & 5.5).

Escalates visual sourcing through a strict 5-tier safety hierarchy:
    1. DIRECT VERIFIED STOCK (Phase 5.3)
    2. CONTEXTUAL VERIFIED STOCK (Phase 5.3)
    3. REAL SCIENTIFIC / DOCUMENTARY SOURCE (NASA / Wikimedia scientific)
    4. AI-GENERATED VISUAL (Grounded strictly in MustShow, verified by Gemini Vision)
    5. SAFE PROCEDURAL FALLBACK CARD (Neutral typography card)

Zero arbitrary or uninspected media is ever rendered.
Feature-gated via VISUAL_FALLBACK_ENGINE (default false) and VISUAL_AI_ENABLED (default false).

Central Invariant:
    NO ASSET ENTERS THE RENDERER UNLESS ITS PROVENANCE STATE IS EXPLICITLY RENDERABLE
    AND ITS REQUIRED VERIFICATION GATE HAS PASSED.
    Bounded renderable states:
        VERIFIED_STOCK, VERIFIED_REAL_SOURCE, VERIFIED_AI, VERIFIED_PROCEDURAL.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
import concurrent.futures
import io
from PIL import Image
from dataclasses import dataclass, field, replace
from typing import Any, Callable

import job_budget
import render_trace
import scene_vision
import stock_media
from stock_media import (
    Asset,
    STATE_FALLBACK_UNVERIFIED,
    STATE_UNSEEN,
    STATE_VISION_VERIFIED,
)
import visual_intelligence
from visual_intelligence import (
    AIVisualSpecification,
    FEASIBILITY_ABSTRACT,
    FEASIBILITY_FILMABLE_COMMON,
    FEASIBILITY_FILMABLE_RARE,
    FEASIBILITY_SCIENTIFIC,
    FEASIBILITY_SPECULATIVE,
    build_ai_visual_spec,
    classify_visual_feasibility,
)

# ---------------------------------------------------------------------------
# Source Types & Safety States (Phase 5.4 & 5.5)
# ---------------------------------------------------------------------------
SOURCE_STOCK = "STOCK"
SOURCE_REAL_SOURCE = "REAL_SOURCE"
SOURCE_AI_GENERATED = "AI_GENERATED"
SOURCE_AI_STILL = "AI_GENERATED_STILL"
SOURCE_PROCEDURAL = "PROCEDURAL"

# Renderable Provenance States (Strictly Bounded)
VERIFIED_STOCK = "VERIFIED_STOCK"
VERIFIED_REAL_SOURCE = "VERIFIED_REAL_SOURCE"
VERIFIED_AI = "VERIFIED_AI"
VERIFIED_PROCEDURAL = "VERIFIED_PROCEDURAL"
# A generated card is a renderable placeholder, not semantic evidence.
PROCEDURAL_UNVERIFIED = "PROCEDURAL_UNVERIFIED"


# AI Generation Statuses (Explicit Taxonomy - Requirement 3)
STATUS_AI_REQUESTED = "AI_GENERATION_REQUESTED"
STATUS_AI_SUCCEEDED = "AI_GENERATION_SUCCEEDED"
STATUS_AI_FAILED = "AI_GENERATION_FAILED"
STATUS_AI_DISABLED = "AI_GENERATION_DISABLED"
STATUS_AI_TIMEOUT = "AI_GENERATION_TIMEOUT"
STATUS_AI_OUTPUT_MISSING = "AI_GENERATION_OUTPUT_MISSING"
STATUS_AI_OUTPUT_INVALID = "AI_GENERATION_OUTPUT_INVALID"

RENDERABLE_PROVENANCE_STATES = {
    VERIFIED_STOCK,
    VERIFIED_REAL_SOURCE,
    VERIFIED_AI,
    VERIFIED_PROCEDURAL,
}
# A safe placeholder may be included in the MP4, but it is never semantic
# evidence and must remain review-required at export time.
PLACEHOLDER_PROVENANCE_STATES = {PROCEDURAL_UNVERIFIED}

STATE_GENERATED_UNVERIFIED = "generated_unverified"   # NEVER RENDER
STATE_GENERATED_REJECTED = "generated_rejected"       # NEVER RENDER
STATE_GENERATED_VERIFIED = "generated_verified"       # MAY RENDER
STATE_REAL_SOURCE_VERIFIED = "real_source_verified"   # MAY RENDER

# TEMPORARY BETA (2026-09): a Cloudflare image shipped WITHOUT vision
# verification, for a shot where stock genuinely found nothing. It is not in
# RENDERABLE_PROVENANCE_STATES and never becomes VERIFIED_AI; it reaches a
# render only through rescue_shot_unverified(), behind
# VISUAL_AI_UNVERIFIED_RESCUE. Turning the flag off restores gradient cards.
AI_UNVERIFIED = "AI_UNVERIFIED"

# Stock failures that mean "no usable footage exists for this shot". A vision
# rejection or a spent vision budget means footage WAS found, so they never
# qualify: the rescue must not stand in for a stock candidate.
AI_RESCUE_FAILURE_CATEGORIES = frozenset({
    "TRUE_STOCK_SCARCITY", "QUERY_FAILURE", "FILTER_FAILURE",
    "CANDIDATE_POOL_SHORTAGE", "PROVIDER_FAILURE",
})
AI_RESCUE_MIN_BYTES = 2 * 1024
AI_RESCUE_MAX_BYTES = 20 * 1024 * 1024
AI_RESCUE_MIN_SIDE = 256
AI_RESCUE_MAX_SIDE = 8192
AI_RESCUE_FORMATS = frozenset({"PNG", "JPEG", "WEBP"})
# Camera framings rotated across a render's rescue shots. Shots in one beat
# share one requirement, so without this they got near-identical prompts and
# near-identical images (export 3ece1c42, scenes 2:1 and 2:2).
AI_RESCUE_FRAMINGS = (
    "wide establishing shot",
    "close-up detail shot",
    "low-angle dramatic shot",
    "high aerial view",
    "medium shot at eye level",
)
# Perceptual (difference-hash) distance at or below which two images read as
# the same picture. Out of 64 bits.
AI_RESCUE_NEAR_DUPLICATE_BITS = 10


def is_visual_fallback_enabled() -> bool:
    """Directive 1: Feature-gate. Default false until validated."""
    return os.environ.get("VISUAL_FALLBACK_ENGINE", "false").strip().lower() in {"1", "true", "yes", "on"}


def is_ai_unverified_rescue_enabled() -> bool:
    """TEMPORARY BETA flag. Off by default; off means gradient cards as before."""
    return os.environ.get("VISUAL_AI_UNVERIFIED_RESCUE", "false").strip().lower() in {"1", "true", "yes", "on"}


def is_real_source_enabled() -> bool:
    """Directive 13: VISUAL_REAL_SOURCE_ENABLED flag."""
    return os.environ.get("VISUAL_REAL_SOURCE_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def is_ai_enabled() -> bool:
    """Step 11: VISUAL_AI_ENABLED flag."""
    return os.environ.get("VISUAL_AI_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


def max_ai_attempts_per_shot() -> int:
    """Step 5 & 11: Max 2 attempts per shot (VISUAL_AI_MAX_ATTEMPTS)."""
    try:
        val = int(os.environ.get("VISUAL_AI_MAX_ATTEMPTS", "2").strip() or "2")
        return max(1, min(val, 3))
    except ValueError:
        return 2


def max_ai_shots_per_job() -> int:
    """Step 7 & 11: Max AI shots per job (VISUAL_AI_MAX_SHOTS_PER_JOB)."""
    try:
        val = int(os.environ.get("VISUAL_AI_MAX_SHOTS_PER_JOB", "8").strip() or "8")
        return max(1, min(val, 30))
    except ValueError:
        return 8


@dataclass
class VisualFallbackResult:
    """Structured result returned by the Fallback Decision Engine."""
    source_type: str                   # STOCK | REAL_SOURCE | AI_GENERATED | PROCEDURAL
    status: str                        # VERIFIED | FAILED
    path: str | None = None            # Local filesystem path to media
    provenance: dict = field(default_factory=dict)
    verification: scene_vision.Verdict | None = None
    reason: str = ""
    attempts: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Prompt Construction (Phase 5.5 Step 3 & Phase 5.4 Compatibility)
# ---------------------------------------------------------------------------
def build_must_show_prompt(
    must_show: scene_vision.MustShow,
    evidence_type: str = "DIRECT",
    narration: str = "",
    feedback_rejection: str = ""
) -> str:
    """Construct a generative prompt strictly grounded in MustShow (Step 3)."""
    subject = getattr(must_show, "subject", "") or "cosmic phenomenon"
    action = getattr(must_show, "action", "") or "physical process occurring"
    setting = getattr(must_show, "setting", "") or "environment"
    rel = getattr(must_show, "relationship", "") or ""
    forbidden = list(getattr(must_show, "forbidden", []) or [])

    prompt_parts = [
        "Vertical 9:16 cinematic scientific visualization.",
        f"Subject: {subject}.",
        f"Action: {action}.",
        f"Setting: {setting}."
    ]
    if rel:
        prompt_parts.append(f"Relationship: {rel}.")

    forbidden_terms = list(forbidden) + [
        "text", "captions", "typography", "letters", "watermark", "logo",
        "human face looking at camera", "fantasy spacecraft"
    ]
    prompt_parts.append(f"Strictly forbidden: No {', no '.join(forbidden_terms)}.")

    if feedback_rejection:
        prompt_parts.append(f"Correction from previous attempt: do NOT show {feedback_rejection}.")

    # Append Phase 5.5 structured fields
    prompt_parts.extend([
        f"SUBJECT: {subject}",
        f"STATE/ACTION: {action}",
        f"ENVIRONMENT: {setting}",
        f"RELATIONSHIP: {rel or subject + ' in ' + setting}",
        "CAMERA/COMPOSITION: vertical 9:16 scientific, cinematic photorealistic composition, subject clearly visible and framed, no text",
        f"MUST NOT: {', '.join(forbidden_terms)}"
    ])

    return " ".join(prompt_parts)


# ---------------------------------------------------------------------------
# Pluggable AI Generation Abstraction (Phase 5.5 Step 2)
# ---------------------------------------------------------------------------
@dataclass
class VisualGenerationSpec:
    narration: str
    must_show: scene_vision.MustShow
    ai_spec: visual_intelligence.AIVisualSpecification
    evidence_type: str
    duration: float
    out_dir: str
    shot_index: int
    attempt_index: int = 1
    feedback_rejection: str = ""
    aspect_ratio: str = "9:16"


class VisualGenerator(ABC):
    """Abstract base class for generative visual providers."""

    @abstractmethod
    def generate(self, spec: VisualGenerationSpec) -> tuple[str | None, dict]:
        """Generate media conforming to the specification."""
        pass



def _write_ai_debug_sidecar(
    debug_dir: str,
    spec: VisualGenerationSpec,
    meta: dict,
    gen_seconds: float,
    ver_status: str = "PENDING_VERIFICATION",
    ver_seconds: float = 0.0,
    rejection_reason: str = "",
    provenance: str = SOURCE_AI_GENERATED,
    img_saved: str = "",
    error_msg: str = "",
) -> None:
    """Save ai_attempt_<shot>_<attempt>.json sidecar for debugging/diagnostics (Requirement 15)."""
    try:
        os.makedirs(debug_dir, exist_ok=True)
        sidecar_path = os.path.join(debug_dir, f"ai_attempt_{spec.shot_index}_{spec.attempt_index}.json")
        must_show = spec.must_show
        sidecar_data = {
            "shot_id": f"shot_{spec.shot_index}",
            "MustShow": {
                "subject": getattr(must_show, "subject", "") if must_show else "",
                "action": getattr(must_show, "action", "") if must_show else "",
                "setting": getattr(must_show, "setting", "") if must_show else "",
                "relationship": getattr(must_show, "relationship", "") if must_show else "",
                "forbidden": list(getattr(must_show, "forbidden", [])) if must_show else [],
            },
            "generation_prompt": meta.get("prompt", ""),
            "generation_model": meta.get("model", ""),
            "generation_seconds": round(gen_seconds, 3),
            "generation_status": meta.get("status", "UNKNOWN"),
            "verification_status": ver_status,
            "verification_seconds": round(ver_seconds, 3),
            "rejection_reason": rejection_reason,
            "provenance": provenance,
            "error": error_msg or meta.get("error", ""),
            "image_file": img_saved,
        }
        with open(sidecar_path, "w", encoding="utf-8") as f:
            json.dump(sidecar_data, f, indent=2)
    except Exception:
        pass


def generate_ai_visual(
    spec: VisualGenerationSpec,
    model_name: str | None = None,
    timeout: float = 25.0,
    debug_dir: str | None = None,
) -> tuple[str | None, dict]:
    """Fast path for Google Gemini AI image generation with strict bounded timeout and validation.

    Directives:
      1. Uses current Google Gemini image generation API (gemini-3.1-flash-lite-image or GEMINI_IMAGE_MODEL).
      2. Bounded timeout (default 25.0s) so requests never hang indefinitely.
      3. Validates that returned image exists, has non-zero bytes, decodes via PIL, and has valid dimensions.
      4. Distinguishes statuses: AI_GENERATION_REQUESTED, AI_GENERATION_SUCCEEDED, AI_GENERATION_FAILED, AI_GENERATION_TIMEOUT, AI_GENERATION_OUTPUT_MISSING, AI_GENERATION_DISABLED.
      5. Writes debug artifact: ai_attempt_<shot>_<attempt>.png and sidecar JSON into debug_dir.
      6. Never silently falls back to procedural simulation stills.
    """
    model = (model_name or os.environ.get("GEMINI_IMAGE_MODEL", "gemini-3.1-flash-lite-image")).strip()
    debug_dir = debug_dir or os.environ.get("AI_VISUAL_DEBUG_DIR") or os.path.join(spec.out_dir, "ai_visual_debug")

    prompt = build_must_show_prompt(
        spec.must_show, spec.evidence_type, spec.narration, spec.feedback_rejection
    )
    prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]

    meta = {
        "status": STATUS_AI_REQUESTED,
        "provider": "google-genai",
        "model": model,
        "generator": "Gemini",
        "prompt": prompt,
        "prompt_hash": prompt_hash,
        "attempt": spec.attempt_index,
        "shot_index": spec.shot_index,
        "generation_seconds": 0.0,
    }

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        meta.update({
            "status": STATUS_AI_DISABLED,
            "error": "GEMINI_API_KEY is not set",
        })
        _write_ai_debug_sidecar(debug_dir, spec, meta, 0.0, error_msg="GEMINI_API_KEY is not set")
        return None, meta

    start_t = time.monotonic()

    def _do_api_call():
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        cfg = types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(
                aspect_ratio="9:16",
                image_size="1K"
            ),
        )
        return client.models.generate_content(
            model=model,
            contents=[prompt],
            config=cfg,
        )

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            fut = executor.submit(_do_api_call)
            try:
                response = fut.result(timeout=timeout)
            except concurrent.futures.TimeoutError:
                gen_sec = time.monotonic() - start_t
                meta.update({
                    "status": STATUS_AI_TIMEOUT,
                    "error": f"Gemini API request timed out after {timeout:.1f}s",
                    "generation_seconds": round(gen_sec, 3),
                })
                _write_ai_debug_sidecar(debug_dir, spec, meta, gen_sec, error_msg=meta["error"])
                return None, meta
    except Exception as exc:
        gen_sec = time.monotonic() - start_t
        err_msg = str(exc)
        meta.update({
            "status": STATUS_AI_FAILED,
            "error": err_msg,
            "generation_seconds": round(gen_sec, 3),
        })
        _write_ai_debug_sidecar(debug_dir, spec, meta, gen_sec, error_msg=err_msg)
        return None, meta

    gen_sec = time.monotonic() - start_t
    meta["generation_seconds"] = round(gen_sec, 3)

    raw_bytes = None
    if hasattr(response, "parts") and response.parts:
        for part in response.parts:
            if getattr(part, "inline_data", None) is not None:
                raw_bytes = part.inline_data.data
                break

    if not raw_bytes:
        meta.update({
            "status": STATUS_AI_OUTPUT_MISSING,
            "error": "No inline image parts returned in Gemini response",
        })
        _write_ai_debug_sidecar(debug_dir, spec, meta, gen_sec, error_msg=meta["error"])
        return None, meta

    try:
        img = Image.open(io.BytesIO(raw_bytes))
        width, height = img.size
        if width <= 0 or height <= 0:
            raise ValueError(f"Invalid dimensions {width}x{height}")
    except Exception as img_err:
        meta.update({
            "status": STATUS_AI_OUTPUT_INVALID,
            "error": f"Image decoding failed: {img_err}",
        })
        _write_ai_debug_sidecar(debug_dir, spec, meta, gen_sec, error_msg=meta["error"])
        return None, meta

    # Save to spec destination
    os.makedirs(spec.out_dir, exist_ok=True)
    out_img_path = os.path.join(spec.out_dir, f"ai_gen_{spec.shot_index}_{spec.attempt_index}_{prompt_hash}.png")
    with open(out_img_path, "wb") as f:
        f.write(raw_bytes)

    # Save to debug artifact location: ai_attempt_<shot>_<attempt>.png
    os.makedirs(debug_dir, exist_ok=True)
    debug_img_path = os.path.join(debug_dir, f"ai_attempt_{spec.shot_index}_{spec.attempt_index}.png")
    with open(debug_img_path, "wb") as f:
        f.write(raw_bytes)

    meta.update({
        "status": STATUS_AI_SUCCEEDED,
        "source_type": SOURCE_AI_STILL,
        "asset_id": f"ai-{prompt_hash}",
        "still_path": out_img_path,
        "debug_path": debug_img_path,
        "dimensions": f"{width}x{height}",
    })
    _write_ai_debug_sidecar(debug_dir, spec, meta, gen_sec, img_saved=debug_img_path)
    return out_img_path, meta



def cloudflare_image_api_url() -> str:
    """The Worker endpoint, from the environment only.

    Deliberately no default. A URL written into the code sends generation to
    whichever personal test Worker was committed, with this backend's key
    attached, the moment the feature is switched on.
    """
    return os.environ.get("CLOUDFLARE_IMAGE_API_URL", "").strip()


def cloudflare_image_api_key() -> str:
    """Read Cloudflare API key securely from backend environment."""
    return os.environ.get("CLOUDFLARE_IMAGE_API_KEY", "").strip()


def build_cloudflare_prompt(spec: VisualGenerationSpec) -> str:
    """Construct a detailed prompt for Cloudflare Workers AI from AIVisualSpecification fields.

    Builds prompt incorporating:
      - subject
      - action_or_state
      - environment
      - spatial_relationship
      - composition
      - important_context
      - prohibited_elements
      - rejection_feedback (if guided retry)
    """
    ai_spec = spec.ai_spec
    if not ai_spec and spec.must_show:
        ai_spec = visual_intelligence.build_ai_visual_spec(
            must_show=spec.must_show,
            narration=spec.narration,
            feedback_rejection=spec.feedback_rejection,
        )

    if ai_spec:
        subject = ai_spec.subject
        action = ai_spec.action_or_state
        environment = ai_spec.environment
        rel = ai_spec.spatial_relationship
        composition = ai_spec.composition
        context = ai_spec.important_context
        prohibited = list(ai_spec.prohibited_elements)
    else:
        must_show = spec.must_show
        subject = getattr(must_show, "subject", "") or "cosmic phenomenon"
        action = getattr(must_show, "action", "") or "physical process occurring"
        environment = getattr(must_show, "setting", "") or "environment"
        rel = getattr(must_show, "relationship", "") or f"{subject} in {environment}"
        composition = "vertical 9:16 scientific, cinematic photorealistic composition, subject clearly visible and framed, no text"
        context = spec.narration
        prohibited = list(getattr(must_show, "forbidden", []) or [])

    prohibited_standard = [
        "text", "captions", "typography", "letters", "watermark", "logo",
        "human face looking at camera", "fantasy spacecraft"
    ]
    for p in prohibited_standard:
        if p not in [x.lower() for x in prohibited]:
            prohibited.append(p)

    parts = [
        "Vertical cinematic scientific photorealistic visualization.",
        f"Subject: {subject}.",
        f"Action or state: {action}.",
        f"Environment: {environment}.",
        f"Spatial relationship: {rel}.",
        f"Composition: {composition}."
    ]
    if context:
        parts.append(f"Important context: {context}.")
    if spec.feedback_rejection:
        parts.append(f"CRITICAL CORRECTION from previous attempt: do NOT show {spec.feedback_rejection}.")

    parts.append(f"Strictly prohibited: No {', no '.join(prohibited)}.")
    return " ".join(parts)


def generate_cloudflare_visual(
    spec: VisualGenerationSpec,
    api_url: str | None = None,
    api_key: str | None = None,
    timeout: float = 35.0,
    debug_dir: str | None = None,
) -> tuple[str | None, dict]:
    """Dispatch image generation to Cloudflare Workers AI with validation and telemetry.

    Directives:
      1. POST detailed prompt to Cloudflare Worker.
      2. Authenticate using Bearer token from backend secret.
      3. Validates HTTP response status.
      4. Validates that response is actually a valid image by decoding via Pillow (never trusts Content-Type alone).
      5. Saves image artifact to disk.
      6. Writes debug sidecar JSON and image into debug_dir.
      7. NEVER marks state VERIFIED_AI before Vision verification succeeds.
    """
    url = (api_url or cloudflare_image_api_url()).strip()
    key = (api_key if api_key is not None else cloudflare_image_api_key()).strip()
    debug_dir = debug_dir or os.environ.get("AI_VISUAL_DEBUG_DIR") or os.path.join(spec.out_dir, "ai_visual_debug")

    prompt = build_cloudflare_prompt(spec)
    prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]

    meta = {
        "status": STATUS_AI_REQUESTED,
        "provider": "cloudflare_workers_ai",
        "source": "cloudflare_worker",
        "model": "cloudflare-workers-ai",
        "generator": "CloudflareAIVisualGenerator",
        "prompt": prompt,
        "prompt_hash": prompt_hash,
        "attempt": spec.attempt_index,
        "shot_index": spec.shot_index,
        "generation_seconds": 0.0,
    }

    if not key:
        meta.update({
            "status": STATUS_AI_DISABLED,
            "error": "CLOUDFLARE_IMAGE_API_KEY is not set",
        })
        _write_ai_debug_sidecar(debug_dir, spec, meta, 0.0, error_msg=meta["error"])
        return None, meta

    if not url:
        meta.update({
            "status": STATUS_AI_DISABLED,
            "error": "CLOUDFLARE_IMAGE_API_URL is not set",
        })
        _write_ai_debug_sidecar(debug_dir, spec, meta, 0.0, error_msg=meta["error"])
        return None, meta

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {key}",
        "User-Agent": "PromptToShort-VisualEngine/1.0 (Linux; x86_64)"
    }
    payload = json.dumps({"prompt": prompt}).encode("utf-8")

    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")

    t0 = time.monotonic()
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
        try:
            status_code = getattr(resp, "status", 200)
            content_type = resp.headers.get("Content-Type", "") if hasattr(resp, "headers") else ""
            raw_bytes = resp.read()
        finally:
            if hasattr(resp, "close"):
                resp.close()
    except urllib.error.HTTPError as exc:
        gen_sec = round(time.monotonic() - t0, 3)
        meta["generation_seconds"] = gen_sec
        meta["status"] = STATUS_AI_FAILED
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        meta["error"] = f"HTTP {exc.code} {exc.reason}: {err_body}"
        _write_ai_debug_sidecar(debug_dir, spec, meta, gen_sec, error_msg=meta["error"])
        return None, meta
    except Exception as exc:
        gen_sec = round(time.monotonic() - t0, 3)
        meta["generation_seconds"] = gen_sec
        is_timeout = isinstance(exc, (TimeoutError, urllib.error.URLError)) and "timed out" in str(exc).lower()
        meta["status"] = STATUS_AI_TIMEOUT if is_timeout else STATUS_AI_FAILED
        meta["error"] = f"{type(exc).__name__}: {exc}"
        _write_ai_debug_sidecar(debug_dir, spec, meta, gen_sec, error_msg=meta["error"])
        return None, meta

    gen_sec = round(time.monotonic() - t0, 3)
    meta["generation_seconds"] = gen_sec

    # Validate image bytes using Pillow - DO NOT TRUST Content-Type ALONE!
    if not raw_bytes:
        meta.update({
            "status": STATUS_AI_OUTPUT_MISSING,
            "error": "Empty response body from Cloudflare Worker",
        })
        _write_ai_debug_sidecar(debug_dir, spec, meta, gen_sec, error_msg=meta["error"])
        return None, meta

    try:
        from PIL import Image
        img = Image.open(io.BytesIO(raw_bytes))
        img.verify()
        img = Image.open(io.BytesIO(raw_bytes))
        width, height = img.size
        img_format = (img.format or "JPEG").lower()
        if width <= 0 or height <= 0:
            raise ValueError(f"Invalid image dimensions: {width}x{height}")
    except Exception as exc:
        meta.update({
            "status": STATUS_AI_OUTPUT_INVALID,
            "error": f"Image decoding/validation failed: {exc}",
        })
        _write_ai_debug_sidecar(debug_dir, spec, meta, gen_sec, error_msg=meta["error"])
        return None, meta

    # Save to spec destination
    ext = "png" if "png" in img_format else "jpg"
    os.makedirs(spec.out_dir, exist_ok=True)
    out_img_path = os.path.join(spec.out_dir, f"cf_gen_{spec.shot_index}_{spec.attempt_index}_{prompt_hash}.{ext}")
    with open(out_img_path, "wb") as f:
        f.write(raw_bytes)

    # Save to debug artifact location: ai_attempt_<shot>_<attempt>.<ext>
    os.makedirs(debug_dir, exist_ok=True)
    debug_img_path = os.path.join(debug_dir, f"ai_attempt_{spec.shot_index}_{spec.attempt_index}.{ext}")
    with open(debug_img_path, "wb") as f:
        f.write(raw_bytes)

    meta.update({
        "status": STATUS_AI_SUCCEEDED,
        "source_type": SOURCE_AI_STILL,
        "asset_id": f"cf-{prompt_hash}",
        "still_path": out_img_path,
        "still_image_path": out_img_path,
        "debug_path": debug_img_path,
        "dimensions": f"{width}x{height}",
        "provenance": {
            "provider": "cloudflare_workers_ai",
            "source": "cloudflare_worker",
            "state": SOURCE_AI_GENERATED,
            "attempt": spec.attempt_index,
            "artifact_path": out_img_path,
        }
    })
    _write_ai_debug_sidecar(debug_dir, spec, meta, gen_sec, img_saved=debug_img_path)
    return out_img_path, meta


class CloudflareAIVisualGenerator(VisualGenerator):
    """Cloudflare Workers AI Image Generation Adapter (Stable Diffusion XL / Schnell)."""

    def __init__(
        self,
        api_url: str | None = None,
        api_key: str | None = None,
        timeout: float = 35.0,
    ):
        self.api_url = (api_url or cloudflare_image_api_url()).strip()
        self.api_key = (api_key if api_key is not None else cloudflare_image_api_key()).strip()
        self.timeout = float(os.environ.get("CLOUDFLARE_IMAGE_TIMEOUT", str(timeout)))

    def generate(self, spec: VisualGenerationSpec) -> tuple[str | None, dict]:
        return generate_cloudflare_visual(
            spec,
            api_url=self.api_url,
            api_key=self.api_key,
            timeout=self.timeout
        )


class GeminiImageGenerator(VisualGenerator):
    """Google Gemini Image Generation Adapter using google-genai SDK (Nano Banana & Imagen)."""

    def __init__(
        self,
        model_name: str = "gemini-3.1-flash-lite-image",
        timeout: float = 25.0,
        fallback_generator: VisualGenerator | None = None
    ):
        self.model_name = os.environ.get("GEMINI_IMAGE_MODEL", model_name).strip()
        self.timeout = float(os.environ.get("GEMINI_IMAGE_TIMEOUT", str(timeout)))
        # Note: per Directive 3, no silent fallback to procedural simulation when AI requested.
        self.fallback_generator = fallback_generator

    def generate(self, spec: VisualGenerationSpec) -> tuple[str | None, dict]:
        path, meta = generate_ai_visual(spec, model_name=self.model_name, timeout=self.timeout)
        if not path and self.fallback_generator:
            return self.fallback_generator.generate(spec)
        return path, meta


class ProceduralSimulationGenerator(VisualGenerator):
    """Synthesizes high-fidelity scientific simulation still when models are offline/quota-limited."""

    def generate(self, spec: VisualGenerationSpec) -> tuple[str | None, dict]:
        prompt = build_must_show_prompt(
            spec.must_show, spec.evidence_type, spec.narration, spec.feedback_rejection
        )
        prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
        img_path = os.path.join(spec.out_dir, f"sim_gen_{spec.shot_index}_{spec.attempt_index}_{prompt_hash}.jpg")

        text = (spec.must_show.subject + " " + spec.must_show.action + " " + spec.must_show.setting).lower()

        if "space" in text or "planet" in text or "rogue" in text or "orbit" in text:
            lavfi = (
                "nullsrc=s=1080x1920:d=1:r=1,"
                "geq=r='if(gt(random(1),0.997),255,0)':g='if(gt(random(1),0.997),255,0)':b='if(gt(random(1),0.996),255,10)',"
                "boxblur=1:1"
            )
        elif "ice" in text or "freez" in text or "cold" in text:
            lavfi = (
                "nullsrc=s=1080x1920:d=1:r=1,"
                "geq=r='15+5*sin(X/40)':g='30+15*cos(Y/50)':b='70+30*sin(X/30+Y/30)',"
                "noise=alls=15:allf=t+u"
            )
        else:
            lavfi = (
                "nullsrc=s=1080x1920:d=1:r=1,"
                "geq=r='10+10*sin(X/60)':g='20+20*cos(Y/60)':b='40+30*sin((X+Y)/80)',"
                "noise=alls=10:allf=t+u"
            )

        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", lavfi,
            "-frames:v", "1",
            img_path
        ]
        try:
            subprocess.run(cmd, check=True)
            meta = {
                "source_type": SOURCE_AI_STILL,
                "provider": "procedural-simulation",
                "model": "sim-v1",
                "generator": "Simulation",
                "motion_type": "PROCEDURAL",
                "prompt": prompt,
                "prompt_hash": prompt_hash,
                "asset_id": f"sim-{prompt_hash}",
                "attempt": spec.attempt_index,
                "still_path": img_path,
            }
            return img_path, meta
        except Exception as exc:
            return None, {"error": str(exc), "prompt": prompt}


class MockVisualGenerator(VisualGenerator):
    """Deterministic generator for unit testing verification, rejection, and retry flows."""

    def __init__(self, generate_fn: Callable[[VisualGenerationSpec], tuple[str | None, dict]] | None = None):
        self.generate_fn = generate_fn
        self.calls: list[VisualGenerationSpec] = []

    def generate(self, spec: VisualGenerationSpec) -> tuple[str | None, dict]:
        self.calls.append(spec)
        if self.generate_fn:
            return self.generate_fn(spec)
        prompt = build_must_show_prompt(spec.must_show, spec.evidence_type, spec.narration, spec.feedback_rejection)
        prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]
        fake_path = os.path.join(spec.out_dir, f"mock_gen_{spec.shot_index}_{spec.attempt_index}_{prompt_hash}.mp4")
        os.makedirs(spec.out_dir, exist_ok=True)
        # Create minimal valid video or file
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=blue:s=1080x1920:d=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-t", "1",
            fake_path
        ]
        try:
            subprocess.run(cmd, check=True)
        except Exception:
            with open(fake_path, "wb") as f:
                f.write(b"mock video bytes")

        return fake_path, {
            "source_type": SOURCE_AI_STILL,
            "provider": "mock-generator",
            "model": "mock-1",
            "generator": "Mock",
            "motion_type": "PROCEDURAL",
            "prompt": prompt,
            "prompt_hash": prompt_hash,
            "asset_id": f"mock-{spec.shot_index}-{spec.attempt_index}",
            "attempt": spec.attempt_index,
            "still_path": fake_path,
        }


def get_default_generator() -> VisualGenerator:
    """Select visual generator according to environment."""
    provider = os.environ.get("VISUAL_AI_PROVIDER", "").strip().lower()
    if provider == "mock":
        return MockVisualGenerator()
    if provider == "procedural":
        return ProceduralSimulationGenerator()
    if provider in {"cloudflare", "cloudflare_workers_ai"}:
        return CloudflareAIVisualGenerator()
    if provider == "gemini":
        return GeminiImageGenerator()
    # Explicit selection only. Production holds credentials for providers it
    # has not chosen (a Gemini key for vision and story, a Cloudflare key from
    # testing), so the presence of a key must never pick a generator.
    return ProceduralSimulationGenerator()


def convert_image_to_video(image_path: str, duration: float, out_video_path: str) -> str:
    """Convert still image into 1080x1920 video with subtle Ken Burns procedural motion (Step 8)."""
    dur = max(2.0, duration)
    vf = (
        f"scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,"
        f"zoompan=z='min(zoom+0.0008,1.06)':d={int(dur*30)}:s=1080x1920:fps=30"
    )
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-loop", "1", "-i", image_path,
        "-vf", vf, "-t", f"{dur:.3f}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
        out_video_path
    ]
    subprocess.run(cmd, check=True)
    return out_video_path


# ---------------------------------------------------------------------------
# TEMPORARY BETA: unverified Cloudflare rescue for shots stock could not fill
# ---------------------------------------------------------------------------
def validate_generated_image(path: str) -> tuple[dict | None, str]:
    """Technical checks only: a whole, sane image. Says nothing about what it shows.

    Returns (info, "") or (None, reason).
    """
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        return None, f"unreadable image file: {type(exc).__name__}"
    if not AI_RESCUE_MIN_BYTES <= size <= AI_RESCUE_MAX_BYTES:
        return None, f"image is {size} bytes, outside {AI_RESCUE_MIN_BYTES}..{AI_RESCUE_MAX_BYTES}"
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()                    # a full decode: a truncated body fails here
            image_format, (width, height) = image.format, image.size
    except Exception as exc:                # noqa: BLE001 - any decoder error means unusable
        return None, f"not a decodable image ({type(exc).__name__})"
    if image_format not in AI_RESCUE_FORMATS:
        return None, f"unexpected image format {image_format!r}"
    if not (AI_RESCUE_MIN_SIDE <= min(width, height) and max(width, height) <= AI_RESCUE_MAX_SIDE):
        return None, f"image is {width}x{height}, outside {AI_RESCUE_MIN_SIDE}..{AI_RESCUE_MAX_SIDE} px"
    if max(width, height) > 4 * min(width, height):
        return None, f"image aspect {width}x{height} is not a usable frame"
    return {"format": image_format, "width": width, "height": height, "bytes": size,
            "sha256": hashlib.sha256(data).hexdigest()}, ""


def _image_dhash(path: str) -> int:
    """64-bit difference hash: survives re-encoding and small changes, so two
    renders of the same picture compare as equal where their bytes do not."""
    with Image.open(path) as image:
        small = image.convert("L").resize((9, 8), Image.LANCZOS)
    pixels = list(small.tobytes())          # mode L: one byte per pixel
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | int(pixels[row * 9 + col] > pixels[row * 9 + col + 1])
    return bits


def _near_duplicate(used: set[str], digest: int) -> bool:
    """Whether an AI image already in this render looks like `digest`."""
    for key in stock_media.claims_snapshot(used):
        if key.startswith("aihash:"):
            other = int(key.split(":", 1)[1], 16)
            if bin(other ^ digest).count("1") <= AI_RESCUE_NEAR_DUPLICATE_BITS:
                return True
    return False


def compose_vertical_video(image_path: str, duration: float, out_video_path: str,
                           width: int, height: int) -> str:
    """A 1080x1920 segment from a generated still, keeping the whole picture.

    A near-9:16 image is filled as before. Anything wider - Cloudflare returns
    1024x1024 whatever size is asked for - is centred over a blurred, dimmed
    copy of itself instead of being centre-cropped, which cut away almost half
    of a square image. The bands fall where the headline and captions sit.
    """
    if height and abs(width / height - 9 / 16) <= 0.05:
        return convert_image_to_video(image_path, duration, out_video_path)
    dur = max(2.0, duration)
    graph = (
        "[0:v]split=2[fill][pic];"
        "[fill]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
        "boxblur=40:2,eq=brightness=-0.12[bg];"
        "[pic]scale=1080:1920:force_original_aspect_ratio=decrease[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,"
        f"zoompan=z='min(zoom+0.0008,1.06)':d={int(dur * 30)}:s=1080x1920:fps=30,format=yuv420p[v]"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", image_path,
         "-filter_complex", graph, "-map", "[v]", "-t", f"{dur:.3f}",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", out_video_path],
        check=True, timeout=180)
    return out_video_path


def rescue_shot_unverified(
    *,
    span: float,
    beat: Any,
    beat_index: int,
    shot_index: int,
    must_show: scene_vision.MustShow,
    query: str,
    failure_category: str | None,
    used: set[str],
    out_dir: str,
    log: Callable[[str], None],
    budget: Any = None,
    generator: VisualGenerator | None = None,
    trace: Any = None,
) -> dict | None:
    """TEMPORARY BETA: one Cloudflare image, NOT vision-verified, for a shot whose
    stock search genuinely found nothing.

    Returns {"path", "provenance"} with provenance_state AI_UNVERIFIED and
    needsReview, or None - the caller then keeps its gradient card. Never
    calls the vision verifier and never produces a VERIFIED_* state.
    """
    if not is_ai_unverified_rescue_enabled():
        return None
    if failure_category not in AI_RESCUE_FAILURE_CATEGORIES:
        return None
    label = f"beat {beat_index + 1} shot {shot_index + 1}"
    if budget is not None and not budget.claim_ai_shot():
        log(f"   🧪 {label}: AI rescue skipped - the job's AI shot ceiling is reached")
        return None

    generator = generator or CloudflareAIVisualGenerator()
    narration = getattr(beat, "narration", "") or ""
    base_spec = visual_intelligence.build_ai_visual_spec(
        must_show=must_show, query=query, narration=narration)
    # The shot's own search leads. build_ai_visual_spec takes the subject from
    # the BEAT's requirement, which every shot of the beat shares.
    subject = (query or "").strip() or base_spec.subject
    if trace is not None:
        trace.ai_generation_attempted = True
        trace.ai_generation_attempts = 0
        trace.ai_provider = "cloudflare"

    def _failed(status: str, reason: str):
        if budget is not None:
            budget.note_ai_failure()
        if trace is not None:
            trace.ai_generation_status = status
            trace.ai_generation_success = False
            trace.ai_rejection_reason = reason[:160]
        log(f"   🧪 {label}: AI rescue failed ({status}: {reason[:120]}); keeping the gradient card")
        return None

    took = 0.0
    near_duplicate_retry = False
    near_duplicate = False
    for attempt in (1, 2):
        framing = AI_RESCUE_FRAMINGS[(beat_index + shot_index + attempt - 1) % len(AI_RESCUE_FRAMINGS)]
        spec = VisualGenerationSpec(
            narration=narration,
            must_show=must_show,
            ai_spec=replace(
                base_spec,
                subject=subject,
                spatial_relationship=f"{subject}, set in {base_spec.environment}",
                composition=(f"{framing}, vertical 9:16 frame, cinematic photorealistic, "
                             "subject clearly visible, no text")),
            evidence_type="DIRECT",
            duration=span,
            out_dir=out_dir,
            # Unique per shot of the render: artifact file names are built from it.
            shot_index=beat_index * 100 + shot_index,
            attempt_index=attempt,
            feedback_rejection=("the same viewpoint and composition as an earlier scene in this video"
                                if attempt > 1 else ""),
        )
        if trace is not None:
            trace.ai_generation_attempts = attempt
        started = time.monotonic()
        try:
            still, meta = generator.generate(spec)
        except Exception as exc:            # noqa: BLE001 - a provider must never fail the render
            still, meta = None, {"status": STATUS_AI_FAILED, "error": type(exc).__name__}
        took = round(took + time.monotonic() - started, 3)
        if budget is not None:
            budget.note_ai_generation()
        status = meta.get("status") or (STATUS_AI_SUCCEEDED if still else STATUS_AI_FAILED)
        if not still or status != STATUS_AI_SUCCEEDED or not os.path.isfile(still):
            if trace is not None:
                trace.ai_generation_seconds += took
            return _failed(status if status != STATUS_AI_SUCCEEDED else STATUS_AI_OUTPUT_MISSING,
                           str(meta.get("error") or "no image returned"))

        info, problem = validate_generated_image(still)
        if info is None:
            if trace is not None:
                trace.ai_generation_seconds += took
            return _failed(STATUS_AI_OUTPUT_INVALID, problem)

        digest = _image_dhash(still)
        near_duplicate = _near_duplicate(used, digest)
        if near_duplicate and attempt == 1:
            near_duplicate_retry = True
            log(f"   🧪 {label}: AI image looks like an earlier scene; asking once for a different view")
            continue
        break
    if trace is not None:
        trace.ai_generation_seconds += took

    identity = {"provider": "cloudflare", "asset_id": f"cf-{info['sha256'][:16]}"}
    if not stock_media.claim_clip(used, identity):
        return _failed(STATUS_AI_OUTPUT_INVALID, "an identical image is already in this short")
    stock_media.claim_clip(used, {"provider": "aihash", "asset_id": f"{digest:016x}"})
    video = os.path.join(out_dir, f"ai_unverified_{beat_index:02d}_{shot_index}.mp4")
    try:
        compose_vertical_video(still, span, video, info["width"], info["height"])
    except (subprocess.SubprocessError, OSError) as exc:
        stock_media.release_clip(used, identity)
        return _failed(STATUS_AI_FAILED, f"could not turn the image into video ({type(exc).__name__})")

    provenance = {
        "beat": beat_index + 1,
        "shot": shot_index + 1,
        "sceneId": f"{beat_index + 1}:{shot_index + 1}",
        "provider": identity["provider"],
        "asset_id": identity["asset_id"],
        "author": "rshorts (AI-generated)",
        "license": "First-party AI-generated image via Cloudflare Workers AI (unverified beta)",
        "source_url": "",
        "attribution_url": "",
        "media_type": "generated",
        "source_type": SOURCE_AI_STILL,
        "query": query,
        "match": "none",
        "sourceStart": 0.0,
        "retrieval_date": time.strftime("%Y-%m-%d"),
        "provenance_state": AI_UNVERIFIED,
        "verification_state": AI_UNVERIFIED,
        "verified": False,
        "fallback": True,
        "fallback_reason": "ai_unverified_rescue",
        "candidateState": STATE_FALLBACK_UNVERIFIED,
        "verificationState": scene_vision.UNINSPECTED,
        "verificationStatus": "fallback_unverified",
        "verificationReason": "ai_unverified_rescue",
        "needsReview": True,
        "reviewReason": ("AI-generated image (Cloudflare), not checked by vision: stock had "
                         "no usable footage for this line (beta)"),
        "aiRescue": {
            "flag": "VISUAL_AI_UNVERIFIED_RESCUE",
            "visionVerified": False,
            "generator": meta.get("generator"),
            "model": meta.get("model"),
            "source": meta.get("source"),
            "prompt": meta.get("prompt"),
            "promptHash": meta.get("prompt_hash"),
            "attempts": attempt,
            "framing": framing,
            "nearDuplicateRetry": near_duplicate_retry,
            "nearDuplicate": near_duplicate,
            "generationSeconds": took,
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "stockFailureCategory": failure_category,
            "image": info,
        },
    }
    if budget is not None:
        budget.note_ai_success()
    if trace is not None:
        trace.ai_generation_status = STATUS_AI_SUCCEEDED
        trace.ai_generation_success = True
        trace.ai_generation_verified = False
        trace.final_source = SOURCE_AI_STILL
        trace.final_provenance = AI_UNVERIFIED
    log(f"   🧪 {label}: AI rescue image (Cloudflare, UNVERIFIED beta) for '{query}'")
    return {"path": video, "provenance": provenance}


# ---------------------------------------------------------------------------
# Real-Source Search Adapter (Phase 5.4 Directive 6)
# ---------------------------------------------------------------------------
def search_nasa_images(query: str, cache_dir: str, limit: int = 5) -> list[Asset]:
    """Search NASA Images API for authentic public domain scientific imagery (Directive 6)."""
    clean_q = re.sub(r'[^a-zA-Z0-9 ]+', ' ', query).strip()
    if not clean_q:
        return []
    key = hashlib.sha256(clean_q.lower().encode("utf-8")).hexdigest()[:16]
    cache_path = os.path.join(cache_dir, f"nasa-search-{key}.json")

    cached = stock_media._load_json(cache_path)
    if cached and time.time() - cached.get("saved_at", 0) < 86400:
        return [Asset(**item) for item in cached.get("assets", [])]

    url = "https://images-api.nasa.gov/search?" + urllib.parse.urlencode({
        "q": clean_q,
        "media_type": "image"
    })
    req = urllib.request.Request(url, headers={"User-Agent": "Shortsmith-ScienceSearch/1.0"})
    assets: list[Asset] = []
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        items = data.get("collection", {}).get("items", [])[:limit]
        for item in items:
            data_list = item.get("data") or [{}]
            links = item.get("links") or [{}]
            d_block = data_list[0]
            nasa_id = d_block.get("nasa_id")
            title = d_block.get("title") or clean_q
            download_url = links[0].get("href") or ""
            if not download_url or not nasa_id:
                continue
            assets.append(Asset(
                provider="nasa",
                media_type="image",
                asset_id=f"nasa-{nasa_id}",
                title=title,
                source_url=f"https://images.nasa.gov/details/{nasa_id}",
                attribution_url=f"https://images.nasa.gov/details/{nasa_id}",
                download_url=download_url,
                author="NASA",
                license="Public Domain / NASA Guidelines",
                license_url="https://www.nasa.gov/multimedia/guidelines/index.html",
                width=1080,
                height=1920,
                duration=0.0,
                verified_standalone_rights=True,
                tags=clean_q
            ))
        stock_media._save_json(cache_path, {
            "saved_at": time.time(),
            "assets": [stock_media.asdict(a) for a in assets]
        })
    except Exception:
        pass
    return assets


def search_real_sources(
    queries: list[str],
    must_show: scene_vision.MustShow,
    cache_dir: str
) -> list[Asset]:
    """Search configured real-source providers for authoritative footage/images (Directive 6)."""
    results: list[Asset] = []
    seen_ids: set[str] = set()

    for q in queries:
        # 1. NASA Images
        nasa_assets = search_nasa_images(q, cache_dir, limit=4)
        for a in nasa_assets:
            if a.asset_id not in seen_ids:
                results.append(a)
                seen_ids.add(a.asset_id)

        # 2. Wikimedia Commons (already implemented in stock_media)
        try:
            wiki_assets = stock_media._wikimedia(q)
            for a in wiki_assets:
                if a.asset_id not in seen_ids and a.verified_standalone_rights:
                    results.append(a)
                    seen_ids.add(a.asset_id)
        except Exception:
            pass

    return results


# ---------------------------------------------------------------------------
# Fallback Escalation Pipeline (Phase 5.5 AI Visual Rescue)
# ---------------------------------------------------------------------------
def resolve_visual_for_shot(
    *,
    span: float,
    beat: Any,
    shot_index: int,
    beat_index: int,
    chosen_interp: visual_intelligence.VisualInterpretation,
    used: set[str],
    cache_dir: str,
    out_dir: str,
    log: Callable[[str], None],
    context: str = "",
    budget: Any = None,
    generator: VisualGenerator | None = None,
    stock_result: tuple | None = None,
    stock_diag: dict | None = None,
    trace: Any = None,
) -> VisualFallbackResult:
    """Execute the Phase 5.5 visual fallback escalation pipeline.

    Escalation Order:
        1. Phase 5.3 Multi-Query Stock (STOCK)
        2. Real Scientific / Documentary Source (REAL_SOURCE)
        3. AI-Generated Visual (AI_GENERATED, 1 initial + 1 guided retry)
        4. Safe Procedural Fallback Card (PROCEDURAL)
    """
    shot_start_t = time.monotonic()
    debug_dir = os.environ.get("AI_VISUAL_DEBUG_DIR") or os.path.join(out_dir, "ai_visual_debug")

    attempts: list[str] = []
    queries = chosen_interp.queries or [chosen_interp.query]
    must_show = chosen_interp.must_show
    evidence_type = chosen_interp.evidence_type
    feasibility = getattr(chosen_interp, "visual_feasibility", None) or classify_visual_feasibility(must_show, chosen_interp.query)
    generator = generator or get_default_generator()

    label = f"beat {beat_index + 1} shot {shot_index + 1}"

    # -----------------------------------------------------------------------
    # STAGE 1: STOCK (Always first)
    # -----------------------------------------------------------------------
    attempts.append(SOURCE_STOCK)
    per_shot_budget = scene_vision.max_candidates() if scene_vision.enabled() else 0

    if stock_diag is None:
        stock_diag = {}

    stock_t0 = time.monotonic()
    if stock_result is not None:
        found_stock = stock_result
    else:
        def _inspect_stock(path: str, prov: dict):
            if budget is not None and not budget.claim_vision_call():
                log("   job vision budget spent; skipping stock candidate inspection")
                return scene_vision.uninspected(
                    scene_vision.BUDGET_EXHAUSTED,
                    f"job vision budget spent ({budget.vision_calls} calls)"
                )
            start_t = time.monotonic()
            v = scene_vision.verify(path, must_show, cache_dir, duration=span, log_fn=log, context=context)
            took = time.monotonic() - start_t
            if v is not None and not v.cached:
                if trace is not None:
                    trace.gemini_calls += 1
                if budget is not None:
                    budget.release_vision_call(cached=False, seconds=took)
            else:
                if trace is not None:
                    trace.cached_vision_verdicts += 1
                if budget is not None:
                    budget.release_vision_call(cached=True, seconds=0.0)
            return v

        found_stock = stock_media.fetch(
            queries, span, cache_dir, log=log, exclude=used,
            inspect=_inspect_stock if per_shot_budget else None,
            inspect_budget=per_shot_budget,
            shot_index=shot_index,
            evidence_types={q: evidence_type for q in queries},
            must_show=must_show,
            safe_fallback=True,
            narration=getattr(beat, "narration", ""),
            diagnostics_out=stock_diag
        )
    stock_took = time.monotonic() - stock_t0
    if trace is not None:
        trace.stock_search_seconds = round(stock_took, 3)

    if found_stock is not None:
        path, credit, source = found_stock
        verdict = credit.get("vision") or {}
        if credit.get("verified") or credit.get("candidateState") == STATE_VISION_VERIFIED:
            log(f"   🎞️ {label}: verified stock '{credit.get('query')}' ({credit.get('provider')}:{credit.get('asset_id')})")
            credit.update({
                "source_type": SOURCE_STOCK,
                "verification_state": VERIFIED_STOCK,
                "provenance_state": VERIFIED_STOCK,
                "verified": True,
                "fallback": False,
            })
            if trace is not None:
                trace.fallback_pipeline = list(attempts)
                trace.source_attempts = list(attempts)
                trace.final_source = SOURCE_STOCK
                trace.final_provenance = VERIFIED_STOCK
                trace.stock_verified = True
                trace.verification_status = "verified"
                trace.total_shot_seconds = round(time.monotonic() - shot_start_t, 3)
            return VisualFallbackResult(
                source_type=SOURCE_STOCK,
                status="VERIFIED",
                path=path,
                provenance=credit,
                verification=credit.get("verdict_obj"),
                reason="verified_stock_match",
                attempts=attempts
            )

    # Stock failed: check failure category before escalating
    failure_cat = stock_diag.get("failure_category") or "TRUE_STOCK_SCARCITY"
    log(f"   🔍 {label}: stock unavailable/unverified (failure_category: {failure_cat}, feasibility: {feasibility})")

    # If the feature gate is disabled, stop right here at safe fallback card
    if not is_visual_fallback_enabled():
        card_path = os.path.join(out_dir, f"card_{beat_index:02d}_{shot_index}.mp4")
        res = _procedural_fallback_result(
            beat, span, beat_index, shot_index, card_path, failure_cat, attempts, stock_diag
        )
        if trace is not None:
            trace.fallback_pipeline = list(attempts)
            trace.source_attempts = list(attempts)
            trace.final_source = SOURCE_PROCEDURAL
            trace.final_provenance = PROCEDURAL_UNVERIFIED
            trace.total_shot_seconds = round(time.monotonic() - shot_start_t, 3)
        return res

    # -----------------------------------------------------------------------
    # STAGE 2: REAL SCIENTIFIC / DOCUMENTARY SOURCE
    # -----------------------------------------------------------------------
    real_source_appropriate = feasibility in {FEASIBILITY_SCIENTIFIC, FEASIBILITY_FILMABLE_RARE, FEASIBILITY_SPECULATIVE}
    if is_real_source_enabled() and real_source_appropriate:
        real_t0 = time.monotonic()
        attempts.append(SOURCE_REAL_SOURCE)
        log(f"   🔭 {label}: escalating to real scientific source search (NASA/Wikimedia)...")
        real_candidates = search_real_sources(queries, must_show, cache_dir)
        log(f"   🔭 {label}: found {len(real_candidates)} real-source candidates")
        if trace is not None:
            trace.real_source_candidates = len(real_candidates)
            trace.real_source_attempts = min(3, len(real_candidates))

        for r_asset in real_candidates[:3]:
            # Deduplication check
            asset_key = f"{r_asset.provider}:{r_asset.asset_id}"
            if asset_key in used:
                continue

            try:
                r_path, r_prov = stock_media.download_cached(r_asset, chosen_interp.query, cache_dir)
            except Exception:
                continue

            # If still image, convert to video span
            if r_asset.media_type == "image":
                vid_path = os.path.join(out_dir, f"real_{shot_index}_{r_asset.asset_id}.mp4")
                try:
                    ff_start = time.monotonic()
                    r_path = convert_image_to_video(r_path, span, vid_path)
                    if trace is not None:
                        trace.ffmpeg_seconds += round(time.monotonic() - ff_start, 3)
                except Exception:
                    continue

            # Check vision budget before inspecting
            if budget is not None and not budget.claim_vision_call():
                log(f"   job vision budget spent; skipping real-source inspection ({asset_key})")
                break

            start_t = time.monotonic()
            verdict = scene_vision.verify(r_path, must_show, cache_dir, duration=span, log_fn=log, context=context)
            took = time.monotonic() - start_t

            if verdict is not None and not verdict.cached:
                if trace is not None:
                    trace.gemini_calls += 1
                if budget is not None:
                    budget.release_vision_call(cached=False, seconds=took)
            else:
                if trace is not None:
                    trace.cached_vision_verdicts += 1
                if budget is not None:
                    budget.release_vision_call(cached=True, seconds=0.0)

            if verdict and verdict.usable():
                real_took = time.monotonic() - real_t0
                if trace is not None:
                    trace.real_source_seconds = round(real_took, 3)
                log(f"   ✅ {label}: real-source candidate VERIFIED ({r_asset.provider}:{r_asset.asset_id})")
                used.add(asset_key)
                r_prov.update({
                    "source_type": SOURCE_REAL_SOURCE,
                    "provider": r_asset.provider,
                    "asset_id": r_asset.asset_id,
                    "source_url": r_asset.source_url,
                    "license": r_asset.license,
                    "verified": True,
                    "candidateState": STATE_REAL_SOURCE_VERIFIED,
                    "verificationStatus": "verified",
                    "verification_state": VERIFIED_REAL_SOURCE,
                    "provenance_state": VERIFIED_REAL_SOURCE,
                    "retrievalDiagnostics": stock_diag
                })
                if trace is not None:
                    trace.fallback_pipeline = list(attempts)
                    trace.source_attempts = list(attempts)
                    trace.final_source = SOURCE_REAL_SOURCE
                    trace.final_provenance = VERIFIED_REAL_SOURCE
                    trace.real_source_verified = True
                    trace.verification_status = "verified"
                    trace.total_shot_seconds = round(time.monotonic() - shot_start_t, 3)
                return VisualFallbackResult(
                    source_type=SOURCE_REAL_SOURCE,
                    status="VERIFIED",
                    path=r_path,
                    provenance=r_prov,
                    verification=verdict,
                    reason="real_source_verified",
                    attempts=attempts
                )
            else:
                log(f"   ❌ {label}: real-source candidate rejected: {scene_vision.explain(verdict)}")
        real_took = time.monotonic() - real_t0
        if trace is not None:
            trace.real_source_seconds = round(real_took, 3)

    # -----------------------------------------------------------------------
    # STAGE 3: AI-GENERATED VISUAL RESCUE (Phase 5.5 Steps 2-9)
    # -----------------------------------------------------------------------
    ai_appropriate = feasibility in {FEASIBILITY_SPECULATIVE, FEASIBILITY_SCIENTIFIC, FEASIBILITY_FILMABLE_RARE, FEASIBILITY_ABSTRACT}
    can_job_ai = (budget is None or budget.can_generate_ai())

    if is_ai_enabled() and ai_appropriate and can_job_ai:
        attempts.append(SOURCE_AI_GENERATED)
        max_attempts = max_ai_attempts_per_shot()
        rejection_feedback = ""
        if trace is not None:
            trace.ai_generation_attempted = True

        claimed_ai_shot = True
        if budget is not None:
            claimed_ai_shot = budget.claim_ai_shot()

        if claimed_ai_shot:
            for attempt_i in range(1, max_attempts + 1):
                log(f"   🎨 {label}: AI generation attempt {attempt_i}/{max_attempts}...")
                if trace is not None:
                    trace.ai_generation_attempts = attempt_i

                ai_spec = build_ai_visual_spec(
                    must_show=must_show,
                    query=chosen_interp.query,
                    narration=getattr(beat, "narration", ""),
                    context=context,
                    feedback_rejection=rejection_feedback
                )

                gen_spec = VisualGenerationSpec(
                    narration=getattr(beat, "narration", ""),
                    must_show=must_show,
                    ai_spec=ai_spec,
                    evidence_type=evidence_type,
                    duration=span,
                    out_dir=out_dir,
                    shot_index=shot_index,
                    attempt_index=attempt_i,
                    feedback_rejection=rejection_feedback,
                    aspect_ratio="9:16"
                )

                gen_t0 = time.monotonic()
                gen_still_path, gen_meta = generator.generate(gen_spec)
                gen_took = time.monotonic() - gen_t0

                if trace is not None:
                    trace.ai_generation_seconds += round(gen_took, 3)

                gen_status = gen_meta.get("status", "")
                if not gen_status:
                    gen_status = STATUS_AI_SUCCEEDED if gen_still_path else STATUS_AI_FAILED
                if trace is not None:
                    trace.ai_generation_status = gen_status

                # Check for AI generation failure
                if not gen_still_path or gen_status != STATUS_AI_SUCCEEDED or not os.path.exists(gen_still_path):
                    err_msg = gen_meta.get("error") or "no file generated"
                    log(f"   ⚠️ {label}: AI generation {gen_status}: {err_msg}; escalating to procedural card")
                    if trace is not None:
                        trace.ai_generation_success = False
                        trace.ai_rejection_reason = err_msg
                        trace.ai_provider = gen_meta.get('provider', '')
                    if budget is not None:
                        budget.note_ai_failure()
                    _write_ai_debug_sidecar(
                        debug_dir=debug_dir,
                        spec=gen_spec,
                        meta=gen_meta,
                        gen_seconds=gen_took,
                        ver_status="NOT_INSPECTED",
                        ver_seconds=0.0,
                        rejection_reason=err_msg,
                        provenance=SOURCE_AI_GENERATED,
                        error_msg=err_msg,
                    )
                    # CRITICAL REQUIREMENT 10: DO NOT RETRY AFTER INFRASTRUCTURE/GENERATION FAILURE
                    break

                # Generation succeeded
                if trace is not None:
                    trace.ai_generation_success = True
                if budget is not None:
                    budget.note_ai_generation()

                ai_key = f"ai:{gen_meta.get('prompt_hash')}"
                if ai_key in used:
                    log(f"   ⚠️ {label}: AI image prompt duplicate detected in this short ({ai_key}); requesting retry")
                    rejection_feedback = "image was visually repetitive of an earlier scene in this short"
                    continue

                # Check vision budget before inspecting
                if budget is not None and not budget.claim_vision_call():
                    log(f"   job vision budget spent; skipping AI verification on attempt {attempt_i}")
                    break

                # VERIFY WITH GEMINI VISION directly on still image (no ffmpeg needed for inspection)
                ver_t0 = time.monotonic()
                verdict = scene_vision.verify(gen_still_path, must_show, cache_dir, duration=span, log_fn=log, context=context)
                ver_took = time.monotonic() - ver_t0

                if trace is not None:
                    trace.ai_verification_seconds += round(ver_took, 3)

                if verdict is not None and not verdict.cached:
                    if trace is not None:
                        trace.gemini_calls += 1
                    if budget is not None:
                        budget.release_vision_call(cached=False, seconds=ver_took)
                else:
                    if trace is not None:
                        trace.cached_vision_verdicts += 1
                    if budget is not None:
                        budget.release_vision_call(cached=True, seconds=0.0)

                if verdict and verdict.usable():
                    log(f"   ✅ {label}: AI generated visual VERIFIED on attempt {attempt_i}!")
                    used.add(ai_key)
                    ai_asset_id = gen_meta.get("asset_id", f"ai-{shot_index}-{attempt_i}")
                    used.add(f"{gen_meta.get('provider')}:{ai_asset_id}")

                    # Convert still image to video for final output (only for the verified asset!)
                    ff_t0 = time.monotonic()
                    final_vid_path = os.path.join(out_dir, f"ai_final_{beat_index:02d}_{shot_index}.mp4")
                    try:
                        final_vid_path = convert_image_to_video(gen_still_path, span, final_vid_path)
                    except Exception as exc:
                        log(f"   ⚠️ {label}: ffmpeg conversion failed, using source directly: {exc}")
                        final_vid_path = gen_still_path
                    ff_took = time.monotonic() - ff_t0
                    if trace is not None:
                        trace.ffmpeg_seconds += round(ff_took, 3)

                    ai_provider = gen_meta.get("provider", "google-genai")
                    ai_source = gen_meta.get("source", "cloudflare_worker" if "cloudflare" in ai_provider else "gemini")
                    ai_generator = gen_meta.get("generator", "Gemini")

                    prov_record = {
                        "provider": ai_provider,
                        "source": ai_source,
                        "state": VERIFIED_AI,
                        "attempt": attempt_i,
                        "artifact_path": gen_still_path,
                        "verification": verdict.as_evidence() if hasattr(verdict, "as_evidence") else vars(verdict),
                    }

                    gen_meta.update({
                        "source_type": SOURCE_AI_STILL,
                        "candidateState": STATE_GENERATED_VERIFIED,
                        "verification_state": VERIFIED_AI,
                        "provenance_state": VERIFIED_AI,
                        "verified": True,
                        "fallback": False,
                        "verificationStatus": "verified",
                        "verification_confidence": verdict.confidence,
                        "generator": ai_generator,
                        "motion_type": "PROCEDURAL",
                        "still_image_path": gen_still_path,
                        "asset_id": ai_asset_id,
                        "provider": ai_provider,
                        "source": ai_source,
                        "state": VERIFIED_AI,
                        "attempt": attempt_i,
                        "artifact_path": gen_still_path,
                        "verification": prov_record["verification"],
                        "provenance": prov_record,
                        "license": f"First-party AI generated visual via {ai_provider} (MustShow verified)",
                        "retrievalDiagnostics": stock_diag,
                        "must_show": {
                            "subject": must_show.subject,
                            "action": must_show.action,
                            "setting": must_show.setting,
                            "relationship": must_show.relationship,
                            "forbidden": list(must_show.forbidden)
                        }
                    })

                    _write_ai_debug_sidecar(
                        debug_dir=debug_dir,
                        spec=gen_spec,
                        meta=gen_meta,
                        gen_seconds=gen_took,
                        ver_status="VERIFIED",
                        ver_seconds=ver_took,
                        rejection_reason="",
                        provenance=VERIFIED_AI,
                        img_saved=gen_still_path,
                    )

                    if trace is not None:
                        trace.fallback_pipeline = list(attempts)
                        trace.source_attempts = list(attempts)
                        trace.final_source = SOURCE_AI_GENERATED
                        trace.final_provenance = VERIFIED_AI
                        trace.ai_generation_verified = True
                        trace.ai_provider = ai_provider
                        trace.ai_verification_result = "PASS"
                        trace.verification_status = "verified"
                        trace.total_shot_seconds = round(time.monotonic() - shot_start_t, 3)
                    return VisualFallbackResult(
                        source_type=SOURCE_AI_GENERATED,
                        status="VERIFIED",
                        path=final_vid_path,
                        provenance=gen_meta,
                        verification=verdict,
                        reason=f"ai_generated_verified_attempt_{attempt_i}",
                        attempts=attempts
                    )
                else:
                    explain_msg = scene_vision.explain(verdict) if verdict else "no verdict"
                    reason_msg = getattr(verdict, "reason", "") or ""
                    detail_msg = getattr(verdict, "detail", "") or ""
                    rejection_feedback = reason_msg or detail_msg or explain_msg
                    log(f"   ❌ {label}: AI visual rejected on attempt {attempt_i}: {explain_msg}")

                    _write_ai_debug_sidecar(
                        debug_dir=debug_dir,
                        spec=gen_spec,
                        meta=gen_meta,
                        gen_seconds=gen_took,
                        ver_status="REJECTED",
                        ver_seconds=ver_took,
                        rejection_reason=explain_msg,
                        provenance=SOURCE_AI_GENERATED,
                        img_saved=gen_still_path,
                    )

                    if trace is not None:
                        trace.ai_generation_rejected += 1
                        trace.ai_verification_result = "REJECT"
                        trace.ai_rejection_reason = explain_msg

    # -----------------------------------------------------------------------
    # STAGE 4: SAFE PROCEDURAL FALLBACK CARD
    # -----------------------------------------------------------------------
    attempts.append(SOURCE_PROCEDURAL)
    card_path = os.path.join(out_dir, f"card_{beat_index:02d}_{shot_index}.mp4")
    res = _procedural_fallback_result(
        beat, span, beat_index, shot_index, card_path, failure_cat, attempts, stock_diag
    )
    if trace is not None:
        trace.fallback_pipeline = list(attempts)
        trace.source_attempts = list(attempts)
        trace.final_source = SOURCE_PROCEDURAL
        trace.final_provenance = PROCEDURAL_UNVERIFIED
        trace.total_shot_seconds = round(time.monotonic() - shot_start_t, 3)
    return res


    # -----------------------------------------------------------------------
    # STAGE 2: REAL SCIENTIFIC / DOCUMENTARY SOURCE
    # -----------------------------------------------------------------------
    real_source_appropriate = feasibility in {FEASIBILITY_SCIENTIFIC, FEASIBILITY_FILMABLE_RARE, FEASIBILITY_SPECULATIVE}
    if is_real_source_enabled() and real_source_appropriate:
        attempts.append(SOURCE_REAL_SOURCE)
        log(f"   🔭 {label}: escalating to real scientific source search (NASA/Wikimedia)...")
        real_candidates = search_real_sources(queries, must_show, cache_dir)
        log(f"   🔭 {label}: found {len(real_candidates)} real-source candidates")
        if trace is not None:
            trace.real_source_candidates = len(real_candidates)
            trace.real_source_attempts = min(3, len(real_candidates))

        for r_asset in real_candidates[:3]:
            # Deduplication check
            asset_key = f"{r_asset.provider}:{r_asset.asset_id}"
            if asset_key in used:
                continue

            try:
                r_path, r_prov = stock_media.download_cached(r_asset, chosen_interp.query, cache_dir)
            except Exception:
                continue

            # If still image, convert to video span
            if r_asset.media_type == "image":
                vid_path = os.path.join(out_dir, f"real_{shot_index}_{r_asset.asset_id}.mp4")
                try:
                    r_path = convert_image_to_video(r_path, span, vid_path)
                except Exception:
                    continue

            # Check vision budget before inspecting
            if budget is not None and not budget.claim_vision_call():
                log(f"   job vision budget spent; skipping real-source inspection ({asset_key})")
                break

            start_t = time.monotonic()
            verdict = scene_vision.verify(r_path, must_show, cache_dir, duration=span, log_fn=log, context=context)
            took = time.monotonic() - start_t

            if verdict is not None and not verdict.cached:
                if trace is not None:
                    trace.gemini_calls += 1
                if budget is not None:
                    budget.release_vision_call(cached=False, seconds=took)
            else:
                if budget is not None:
                    budget.release_vision_call(cached=True, seconds=0.0)

            if verdict and verdict.usable():
                log(f"   ✅ {label}: real-source candidate VERIFIED ({r_asset.provider}:{r_asset.asset_id})")
                used.add(asset_key)
                r_prov.update({
                    "source_type": SOURCE_REAL_SOURCE,
                    "provider": r_asset.provider,
                    "asset_id": r_asset.asset_id,
                    "source_url": r_asset.source_url,
                    "license": r_asset.license,
                    "verified": True,
                    "candidateState": STATE_REAL_SOURCE_VERIFIED,
                    "verificationStatus": "verified",
                    "verification_state": VERIFIED_REAL_SOURCE,
                    "provenance_state": VERIFIED_REAL_SOURCE,
                    "retrievalDiagnostics": stock_diag
                })
                if trace is not None:
                    trace.fallback_pipeline = list(attempts)
                    trace.source_attempts = list(attempts)
                    trace.final_source = SOURCE_REAL_SOURCE
                    trace.final_provenance = VERIFIED_REAL_SOURCE
                    trace.real_source_verified = True
                return VisualFallbackResult(
                    source_type=SOURCE_REAL_SOURCE,
                    status="VERIFIED",
                    path=r_path,
                    provenance=r_prov,
                    verification=verdict,
                    reason="real_source_verified",
                    attempts=attempts
                )
            else:
                log(f"   ❌ {label}: real-source candidate rejected: {scene_vision.explain(verdict)}")

    # -----------------------------------------------------------------------
    # STAGE 3: AI-GENERATED VISUAL RESCUE (Phase 5.5 Steps 2-9)
    # -----------------------------------------------------------------------
    ai_appropriate = feasibility in {FEASIBILITY_SPECULATIVE, FEASIBILITY_SCIENTIFIC, FEASIBILITY_FILMABLE_RARE, FEASIBILITY_ABSTRACT}
    can_job_ai = (budget is None or budget.can_generate_ai())

    if is_ai_enabled() and ai_appropriate and can_job_ai:
        attempts.append(SOURCE_AI_GENERATED)
        max_attempts = max_ai_attempts_per_shot()
        rejection_feedback = ""
        if trace is not None:
            trace.ai_generation_attempted = True

        claimed_ai_shot = True
        if budget is not None:
            claimed_ai_shot = budget.claim_ai_shot()

        if claimed_ai_shot:
            for attempt_i in range(1, max_attempts + 1):
                log(f"   🎨 {label}: AI generation attempt {attempt_i}/{max_attempts}...")
                if budget is not None:
                    budget.note_ai_generation()
                if trace is not None:
                    trace.ai_generation_attempts = attempt_i

                ai_spec = build_ai_visual_spec(
                    must_show=must_show,
                    query=chosen_interp.query,
                    narration=getattr(beat, "narration", ""),
                    context=context,
                    feedback_rejection=rejection_feedback
                )

                gen_spec = VisualGenerationSpec(
                    narration=getattr(beat, "narration", ""),
                    must_show=must_show,
                    ai_spec=ai_spec,
                    evidence_type=evidence_type,
                    duration=span,
                    out_dir=out_dir,
                    shot_index=shot_index,
                    attempt_index=attempt_i,
                    feedback_rejection=rejection_feedback,
                    aspect_ratio="9:16"
                )

                gen_still_path, gen_meta = generator.generate(gen_spec)
                if not gen_still_path or not os.path.exists(gen_still_path):
                    log(f"   ⚠️ {label}: AI generator returned no file ({gen_meta.get('error')})")
                    continue

                ai_key = f"ai:{gen_meta.get('prompt_hash')}"
                if ai_key in used:
                    log(f"   ⚠️ {label}: AI image prompt duplicate detected in this short ({ai_key}); requesting retry")
                    rejection_feedback = "image was visually repetitive of an earlier scene in this short"
                    continue

                # Check vision budget before inspecting
                if budget is not None and not budget.claim_vision_call():
                    log(f"   job vision budget spent; skipping AI verification on attempt {attempt_i}")
                    break

                # Prepare candidate video path for verification
                if gen_still_path.endswith((".mp4", ".mov", ".mkv", ".webm")):
                    candidate_vid_path = gen_still_path
                else:
                    candidate_vid_path = os.path.join(out_dir, f"ai_cand_{shot_index}_{attempt_i}.mp4")
                    try:
                        candidate_vid_path = convert_image_to_video(gen_still_path, span, candidate_vid_path)
                    except Exception as exc:
                        log(f"   ⚠️ {label}: ffmpeg conversion failed, using source directly: {exc}")
                        candidate_vid_path = gen_still_path

                # VERIFY WITH GEMINI VISION (MustShow Requirements)
                start_t = time.monotonic()
                verdict = scene_vision.verify(candidate_vid_path, must_show, cache_dir, duration=span, log_fn=log, context=context)
                took = time.monotonic() - start_t

                if verdict is not None and not verdict.cached:
                    if trace is not None:
                        trace.gemini_calls += 1
                    if budget is not None:
                        budget.release_vision_call(cached=False, seconds=took)
                else:
                    if budget is not None:
                        budget.release_vision_call(cached=True, seconds=0.0)

                if verdict and verdict.usable():
                    log(f"   ✅ {label}: AI generated visual VERIFIED on attempt {attempt_i}!")
                    used.add(ai_key)
                    ai_asset_id = gen_meta.get("asset_id", f"ai-{shot_index}-{attempt_i}")
                    used.add(f"{gen_meta.get('provider')}:{ai_asset_id}")

                    final_vid_path = candidate_vid_path
                    if not candidate_vid_path.endswith((".mp4", ".mov", ".mkv", ".webm")):
                        final_vid_path = os.path.join(out_dir, f"ai_final_{beat_index:02d}_{shot_index}.mp4")
                        try:
                            final_vid_path = convert_image_to_video(gen_still_path, span, final_vid_path)
                        except Exception:
                            final_vid_path = candidate_vid_path

                    gen_meta.update({
                        "source_type": SOURCE_AI_STILL,
                        "candidateState": STATE_GENERATED_VERIFIED,
                        "verification_state": VERIFIED_AI,
                        "provenance_state": VERIFIED_AI,
                        "verified": True,
                        "fallback": False,
                        "verificationStatus": "verified",
                        "verification_confidence": verdict.confidence,
                        "generator": gen_meta.get("generator", "Gemini"),
                        "motion_type": "PROCEDURAL",
                        "still_image_path": gen_still_path,
                        "asset_id": ai_asset_id,
                        "provider": gen_meta.get("provider", "google-genai"),
                        "license": "First-party AI generated visual (MustShow verified)",
                        "retrievalDiagnostics": stock_diag,
                        "must_show": {
                            "subject": must_show.subject,
                            "action": must_show.action,
                            "setting": must_show.setting,
                            "relationship": must_show.relationship,
                            "forbidden": list(must_show.forbidden)
                        }
                    })
                    if trace is not None:
                        trace.fallback_pipeline = list(attempts)
                        trace.source_attempts = list(attempts)
                        trace.final_source = SOURCE_AI_GENERATED
                        trace.final_provenance = VERIFIED_AI
                        trace.ai_generation_verified = True
                        trace.ai_generation_success = True
                        trace.ai_verification_result = "PASS"
                    return VisualFallbackResult(
                        source_type=SOURCE_AI_GENERATED,
                        status="VERIFIED",
                        path=final_vid_path,
                        provenance=gen_meta,
                        verification=verdict,
                        reason=f"ai_generated_verified_attempt_{attempt_i}",
                        attempts=attempts
                    )
                else:
                    explain_msg = scene_vision.explain(verdict) if verdict else "no verdict"
                    reason_msg = getattr(verdict, "reason", "") or ""
                    detail_msg = getattr(verdict, "detail", "") or ""
                    rejection_feedback = reason_msg or detail_msg or explain_msg
                    log(f"   ❌ {label}: AI visual rejected on attempt {attempt_i}: {explain_msg}")

                    if trace is not None:
                        trace.ai_generation_rejected += 1
                        trace.ai_verification_result = "REJECT"
                        trace.ai_rejection_reason = explain_msg

    # -----------------------------------------------------------------------
    # STAGE 4: SAFE PROCEDURAL FALLBACK CARD
    # -----------------------------------------------------------------------
    attempts.append(SOURCE_PROCEDURAL)
    card_path = os.path.join(out_dir, f"card_{beat_index:02d}_{shot_index}.mp4")
    res = _procedural_fallback_result(
        beat, span, beat_index, shot_index, card_path, failure_cat, attempts, stock_diag
    )
    if trace is not None:
        trace.fallback_pipeline = list(attempts)
        trace.source_attempts = list(attempts)
        trace.final_source = SOURCE_PROCEDURAL
        trace.final_provenance = PROCEDURAL_UNVERIFIED
    return res


def procedural_fallback_provenance(*, beat: int, shot: int, query: str,
                                    reason: str, review_reason: str,
                                    diagnostics: dict | None = None,
                                    attempts: list[str] | None = None) -> dict:
    """Describe a generated card as renderable media, never verified evidence."""
    return {
        "beat": int(beat),
        "shot": int(shot),
        "source_type": SOURCE_PROCEDURAL,
        "verification_state": PROCEDURAL_UNVERIFIED,
        "provenance_state": PROCEDURAL_UNVERIFIED,
        "provider": "rshorts-generated",
        "asset_id": f"gradient-{int(beat)}-{int(shot)}",
        "query": str(query or ""),
        "verified": False,
        "fallback": True,
        "forcedFallback": True,
        "fallback_reason": str(reason or "procedural_fallback").lower(),
        "candidateState": STATE_FALLBACK_UNVERIFIED,
        "verificationStatus": "fallback_unverified",
        "needsReview": True,
        "verificationReason": str(reason or "procedural_fallback").lower(),
        "reviewReason": str(review_reason or "generated fallback requires review"),
        "retrievalDiagnostics": dict(diagnostics or {}),
        "attempts": list(attempts or []),
    }


def _procedural_fallback_result(
    beat: Any,
    span: float,
    beat_index: int,
    shot_index: int,
    card_path: str,
    failure_cat: str,
    attempts: list[str],
    diagnostics: dict
) -> VisualFallbackResult:
    """Generate safe procedural neutral gradient card when all tiers fail."""
    from faceless_local import _gradient_card

    query = getattr(beat, "visual_query", "") or "cosmic scene"
    card_dir = os.path.dirname(card_path)
    if card_dir:
        os.makedirs(card_dir, exist_ok=True)
    _gradient_card(query, card_path, span, beat_index)

    prov = procedural_fallback_provenance(
        beat=beat_index + 1,
        shot=shot_index + 1,
        query=query,
        reason=failure_cat,
        review_reason="no verified footage matched this line",
        diagnostics=diagnostics,
        attempts=attempts,
    )

    return VisualFallbackResult(
        source_type=SOURCE_PROCEDURAL,
        status="FAILED",
        path=card_path,
        provenance=prov,
        verification=scene_vision.uninspected(scene_vision.PROVIDER_FAILURE, "safe procedural card"),
        reason=f"fallback_to_procedural_{failure_cat.lower()}",
        attempts=attempts
    )
