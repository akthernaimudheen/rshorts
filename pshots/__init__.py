"""Pshots — PromptToShort's deterministic media execution engine.

FIRST-PARTY PACKAGE. Standard library only (plus the ffmpeg and ffprobe
binaries), and nothing in here imports PromptToShort:
`tests/test_pshots_import_boundary.py` holds both lines, and it also holds that
PromptToShort reaches Pshots through this module's names and nothing else.

PromptToShort decides what a video is. Pshots makes exactly that video and
proves it did. The contract is the EditPlan (docs/pshots/EDITPLAN_V1.md); the
engine's promises are docs/pshots/ENGINE_V1.md; the decision record is
docs/adr/0001-pshots-media-engine.md.

P0: the canonical EditPlan, the frame timebase, plan validation, cadence
evaluation and media hashes. P1: `render` and `verify`. Nothing in production
calls either yet; `PSHOTS_ENGINE_ENABLED` stays false.
"""

from ._inputs import font_set_sha256
from ._profile import ENGINE_VERSION
from ._render import render, verify
from ._types import (Control, Inputs, RenderResult, SegmentResult, Toolchain,
                     VerifyResult)
from .cadence import CadenceReport, Check, evaluate_cadence
from .canonical import (MAX_SAFE_INTEGER, CanonicalError, canonical_json,
                        canonical_sha256, check_canonical, parse_canonical_json)
from .errors import ERROR_CODES, EngineError
from .schema import (CONFORM_VERSION, MAX_SECONDS, MAX_SHOTS, PROFILES,
                     ROUNDING_RULE, SCHEMA_NAME, SCHEMA_VERSION, VERIFICATION_STATES,
                     conform_key, media_sha256, plan_sha256, scene_id)
from .timebase import (ALLOWED_FRAME_RATES, ALLOWED_SAMPLE_RATES, SAMPLE_RATE,
                       FrameRate, TimebaseError, audio_samples_for_frames,
                       cut_frames, decimal_to_int, end_frame, frame_position,
                       interior_cut, ms_to_samples, ranges_from_cuts,
                       round_half_up, shot_index_for_frame)
from .validation import PROBLEM_CODES, PlanCheck, Problem, validate_plan

__all__ = [
    "ALLOWED_FRAME_RATES", "ALLOWED_SAMPLE_RATES", "CONFORM_VERSION",
    "ENGINE_VERSION", "ERROR_CODES", "MAX_SAFE_INTEGER", "MAX_SECONDS",
    "MAX_SHOTS", "PROBLEM_CODES", "PROFILES", "ROUNDING_RULE", "SAMPLE_RATE",
    "SCHEMA_NAME", "SCHEMA_VERSION", "VERIFICATION_STATES",
    "CadenceReport", "CanonicalError", "Check", "Control", "EngineError",
    "FrameRate", "Inputs", "PlanCheck", "Problem", "RenderResult",
    "SegmentResult", "TimebaseError", "Toolchain", "VerifyResult",
    "audio_samples_for_frames", "canonical_json", "canonical_sha256",
    "check_canonical", "conform_key", "cut_frames", "decimal_to_int",
    "end_frame", "evaluate_cadence", "font_set_sha256", "frame_position",
    "interior_cut", "media_sha256", "ms_to_samples", "parse_canonical_json",
    "plan_sha256", "ranges_from_cuts", "render", "round_half_up", "scene_id",
    "shot_index_for_frame", "validate_plan", "verify",
]
