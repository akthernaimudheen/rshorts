"""edit_plan.py — build PromptToShort's authoritative EditPlan.

FIRST-PARTY MODULE. P0 of the Pshots integration: docs/adr/0001-pshots-media-engine.md,
schema in docs/pshots/EDITPLAN_V1.md.

PromptToShort decides what a video is; the EditPlan is that decision written
down in a form the media engine can execute and a hash can name. This module
is the only place a plan is made:

* `build_initial`  - version 1, from what a finished render knew;
* `derive`         - the next version, with verified replacement footage;
* `rollback`       - the next version, restoring an earlier version's media;
* `diff`           - exactly what changed between two versions.

PURE, AND NOT WIRED IN
----------------------
No database, storage, files, network or clock: every fact arrives as an
argument, including the timestamp. Nothing in production imports this module
yet, and `tests/test_pshots_import_boundary.py` fails the day something does
before P2 says so. `PSHOTS_ENGINE_ENABLED` is read here and branched on
nowhere.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from dataclasses import dataclass, field
from typing import Mapping

import pshots

ENGINE_FLAG = "PSHOTS_ENGINE_ENABLED"

# The faceless renderer's picture, mirrored rather than imported:
# faceless_local pulls in the whole pipeline, and a pure builder must not.
# tests/test_edit_plan_builder.py reads faceless_local's source and fails if
# these stop matching it.
FACELESS_RATE = pshots.FrameRate(30, 1)                 # faceless_local.FPS
FACELESS_WIDTH, FACELESS_HEIGHT = 1080, 1920            # faceless_local.W, H
FAST_ZOOM_PER_FRAME_PPM = 1_200                         # 0.0012 for shots <= 2.5 s
SLOW_ZOOM_PER_FRAME_PPM = 800                           # 0.0008 otherwise
FAST_ZOOM_MAX_MS = 2_500
ZOOM_LIMIT_PPM = 1_150_000                              # zoom never passes 1.15
STILL_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp",
                            ".tif", ".tiff"})

PROFILE = {"name": "ptshort_vertical_h264", "version": 1}

# Approved retention policy: at most ten versions per export. Enforced where
# versions are made, so no later layer has to remember it.
MAX_EXPORT_VERSIONS = 10

# Half a frame at 30/1. The shot lengths a beat was split into may disagree
# with its measured narration by rounding; beyond this the split is wrong.
SHOT_SPLIT_TOLERANCE_SAMPLES = 800


def engine_enabled(environ: Mapping[str, str] | None = None) -> bool:
    """Whether the Pshots engine may be used. Default off; P0 never branches on it."""
    source = os.environ if environ is None else environ
    return (str(source.get(ENGINE_FLAG, "false")).strip().lower()
            in {"1", "true", "yes", "on"})


class PlanBuildError(ValueError):
    """A plan that must not be made. `code` is stable; `problems` carries
    validate_plan's findings when the plan came out invalid."""

    def __init__(self, code: str, message: str, problems: tuple = ()):
        super().__init__(message)
        self.code = code
        self.problems = problems


@dataclass(frozen=True)
class ShotSpec:
    beat: int
    shot: int
    milliseconds: int               # the shot's planned length (faceless_local.shot_plan)
    source_sha256: str
    source_kind: str                # video | image | card
    in_us: int
    fill: str
    provenance_sha256: str
    verification_state: str         # verified | rejected | uninspected | unknown


@dataclass(frozen=True)
class ExportSpec:
    asset_id: str
    job_id: str | None
    beat_samples: tuple             # measured narration length of each beat, in samples
    shots: tuple                    # ShotSpec, in timeline order
    mix_sha256: str
    mix_channels: int
    overlay: Mapping                # {"kind": "none"} or {"kind": ..., "spec_sha256": ...}
    captions: Mapping               # {"kind": "none"} or {"kind": "ass_burn", ...}
    caption_source: str             # whisper | estimated | none
    caption_timings_sha256: str | None
    script_sha256: str | None
    audio_provenance_sha256: str | None
    actor: str
    at: str


@dataclass(frozen=True)
class Replacement:
    """Footage a creator chose for one scene. Verified, or it is refused."""

    source_sha256: str
    source_kind: str
    in_us: int
    fill: str
    provenance_sha256: str
    verification_state: str


@dataclass(frozen=True)
class PlanDiff:
    changed_scenes: tuple
    added_scenes: tuple
    removed_scenes: tuple
    timeline_changed: bool
    audio_changed: bool
    captions_changed: bool
    overlay_changed: bool
    canvas_changed: bool
    profile_changed: bool
    media_identical: bool = field(default=False)


# --------------------------------------------------------------------------- #
# hashing product-side records
# --------------------------------------------------------------------------- #

def provenance_sha256(entry: Mapping) -> str:
    """Name of one provenance record (an attribution entry, a music credit).

    Product records carry floats - confidence scores, source offsets - so they
    are not canonical plan JSON. They are hashed as sorted-key JSON with
    Python's shortest float spelling, which is stable across CPython builds.
    The plan stores only this hash; the record itself stays where
    PromptToShort already keeps it.
    """
    encoded = json.dumps(entry, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- #
# version 1
# --------------------------------------------------------------------------- #

def _canvas() -> dict:
    return {"width": FACELESS_WIDTH, "height": FACELESS_HEIGHT,
            "sar": {"num": 1, "den": 1}, "pix_fmt": "yuv420p",
            "fps": FACELESS_RATE.as_mapping()}


def _source(sha256, kind, in_us, fill) -> dict:
    return {"sha256": sha256, "kind": kind, "in_us": in_us, "fill": fill}


def _checked(plan: dict, code: str) -> dict:
    check = pshots.validate_plan(plan)
    if not check.ok:
        summary = "; ".join(f"{p.code} at {p.path}" for p in check.problems[:5])
        raise PlanBuildError(code, f"the plan is not valid: {summary}", check.problems)
    return plan


def _boundaries(spec: ExportSpec) -> list:
    """Cumulative sample positions of every shot boundary (T2-T3)."""
    if not spec.beat_samples:
        raise PlanBuildError("no_beats", "an export has at least one narration beat")
    for index, samples in enumerate(spec.beat_samples):
        if type(samples) is not int or samples <= 0:
            raise PlanBuildError("beat_invalid", f"beat {index + 1} has no measured narration")
    by_beat = {}
    for shot in spec.shots:
        by_beat.setdefault(shot.beat, []).append(shot)
    if sorted(by_beat) != list(range(1, len(spec.beat_samples) + 1)):
        raise PlanBuildError("beat_mismatch",
                             "every narration beat needs shots, and every shot a beat")

    boundaries, beat_start = [0], 0
    for beat, beat_length in enumerate(spec.beat_samples, start=1):
        beat_end = beat_start + beat_length
        shots = by_beat[beat]
        if [shot.shot for shot in shots] != list(range(1, len(shots) + 1)):
            raise PlanBuildError("shot_order", f"beat {beat}'s shots are not numbered 1..{len(shots)}")
        planned = 0
        for position, shot in enumerate(shots):
            if type(shot.milliseconds) is not int or shot.milliseconds <= 0:
                raise PlanBuildError("shot_invalid", f"shot {beat}:{shot.shot} has no length")
            planned += shot.milliseconds
            if position < len(shots) - 1:
                boundary = beat_start + pshots.ms_to_samples(planned)
                if boundary >= beat_end:
                    raise PlanBuildError("shot_exceeds_beat",
                                         f"shot {beat}:{shot.shot} runs past the end of its narration")
                boundaries.append(boundary)
        if abs(pshots.ms_to_samples(planned) - beat_length) > SHOT_SPLIT_TOLERANCE_SAMPLES:
            raise PlanBuildError("shot_split_mismatch",
                                 f"beat {beat}'s shots add up to {planned} ms, its narration to "
                                 f"{beat_length} samples")
        # The last shot of a beat ends exactly on the narration, whatever the
        # millisecond plan said: the words are the clock.
        boundaries.append(beat_end)
        beat_start = beat_end
    return boundaries


def build_initial(spec: ExportSpec) -> dict:
    """EditPlan version 1 for a render that has just been decided."""
    ordered = sorted(spec.shots, key=lambda shot: (shot.beat, shot.shot))
    if list(ordered) != list(spec.shots):
        raise PlanBuildError("shot_order", "shots must arrive in timeline order")
    boundaries = _boundaries(spec)
    try:
        cuts = pshots.cut_frames(boundaries, FACELESS_RATE)
    except pshots.TimebaseError as exc:
        raise PlanBuildError("shot_too_short", str(exc)) from None
    frame_count = cuts[-1]
    canvas = _canvas()

    shots, scenes = [], {}
    for index, shot in enumerate(spec.shots):
        entry = {
            "scene_id": pshots.scene_id(shot.beat, shot.shot),
            "beat": shot.beat,
            "shot": shot.shot,
            "samples": [boundaries[index], boundaries[index + 1]],
            "frames": [cuts[index], cuts[index + 1]],
            "picture": {
                "source": _source(shot.source_sha256, shot.source_kind, shot.in_us, shot.fill),
                # Direction by position and pace by length, exactly as the
                # legacy renderer chose them - recorded here so that moving or
                # inserting a shot later cannot silently flip every shot after it.
                "motion": {
                    "kind": "ken_burns",
                    "direction": "push_in" if index % 2 == 0 else "pull_out",
                    "zoom_per_frame_ppm": (FAST_ZOOM_PER_FRAME_PPM
                                           if shot.milliseconds <= FAST_ZOOM_MAX_MS
                                           else SLOW_ZOOM_PER_FRAME_PPM),
                    "zoom_limit_ppm": ZOOM_LIMIT_PPM,
                },
                "conform_version": pshots.CONFORM_VERSION,
            },
        }
        entry["picture"]["conform_key"] = pshots.conform_key(entry, canvas)
        shots.append(entry)
        scenes[entry["scene_id"]] = {
            "provenance_sha256": shot.provenance_sha256,
            "introduced_in": 1,
            "decision": "pipeline",
            "verification_state": shot.verification_state,
        }

    plan = {
        "schema": pshots.SCHEMA_NAME,
        "schema_version": pshots.SCHEMA_VERSION,
        "export": {"asset_id": spec.asset_id, "job_id": spec.job_id},
        "version": 1,
        "parent_version": None,
        "rollback_of": None,
        "created": {"actor": spec.actor, "at": spec.at, "reason": "initial"},
        "media": {
            "canvas": canvas,
            "clock": {"sample_rate": pshots.SAMPLE_RATE, "total_samples": boundaries[-1],
                      "frame_count": frame_count, "range": "half_open",
                      "rounding": pshots.ROUNDING_RULE},
            "shots": shots,
            "overlay": dict(spec.overlay),
            "audio": {"mix_sha256": spec.mix_sha256,
                      "samples": pshots.audio_samples_for_frames(frame_count, FACELESS_RATE),
                      "sample_rate": pshots.SAMPLE_RATE, "channels": spec.mix_channels},
            "captions": dict(spec.captions),
            "profile": dict(PROFILE),
        },
        "product": {
            "script_sha256": spec.script_sha256,
            "scenes": scenes,
            "audio": {"provenance_sha256": spec.audio_provenance_sha256, "introduced_in": 1},
            "captions": {"timings_sha256": spec.caption_timings_sha256,
                         "source": spec.caption_source, "introduced_in": 1},
        },
    }
    return _checked(plan, "invalid_plan")


# --------------------------------------------------------------------------- #
# later versions
# --------------------------------------------------------------------------- #

def _next_version(plan: dict) -> int:
    version = plan["version"] + 1
    if version > MAX_EXPORT_VERSIONS:
        raise PlanBuildError("version_limit",
                             f"an export keeps at most {MAX_EXPORT_VERSIONS} versions")
    return version


def _require_valid(plan, code: str) -> dict:
    check = pshots.validate_plan(plan)
    if not check.ok:
        raise PlanBuildError(code, "the starting plan is not valid", check.problems)
    return plan


def derive(plan: dict, replacements: Mapping[str, Replacement], *, actor: str, at: str) -> dict:
    """The next version: the same video with verified footage in the named scenes.

    Everything else - timing, motion, audio, captions, every other scene - is
    carried over untouched, which is what makes "only shot 7 changed" provable
    by hash rather than by trust.
    """
    _require_valid(plan, "parent_invalid")
    if not replacements:
        raise PlanBuildError("nothing_to_apply", "no scene has a replacement to apply")
    version = _next_version(plan)
    new = copy.deepcopy(plan)
    canvas = new["media"]["canvas"]
    shots = {shot["scene_id"]: shot for shot in new["media"]["shots"]}

    for identity in sorted(replacements):
        replacement = replacements[identity]
        shot = shots.get(identity)
        if shot is None:
            raise PlanBuildError("no_such_scene", f"scene {identity} is not in this export")
        if replacement.verification_state != "verified":
            raise PlanBuildError("candidate_not_verified",
                                 f"scene {identity}: only verified footage can replace a scene")
        source = _source(replacement.source_sha256, replacement.source_kind,
                         replacement.in_us, replacement.fill)
        if source == shot["picture"]["source"]:
            raise PlanBuildError("replacement_unchanged",
                                 f"scene {identity} already uses that footage")
        shot["picture"]["source"] = source
        shot["picture"]["conform_key"] = pshots.conform_key(shot, canvas)
        new["product"]["scenes"][identity] = {
            "provenance_sha256": replacement.provenance_sha256,
            "introduced_in": version,
            "decision": "replaced",
            "verification_state": "verified",
        }

    new["version"] = version
    new["parent_version"] = plan["version"]
    new["rollback_of"] = None
    new["created"] = {"actor": actor, "at": at, "reason": "scene_fix"}
    return _checked(new, "invalid_plan")


def rollback(current: dict, target: dict, *, actor: str, at: str) -> dict:
    """The next version, restoring `target`'s media exactly. Its media hash
    equals the target's, so the retained render can be reused as it is."""
    _require_valid(current, "parent_invalid")
    _require_valid(target, "target_invalid")
    if current["export"]["asset_id"] != target["export"]["asset_id"]:
        raise PlanBuildError("export_mismatch", "a rollback stays within one export")
    if target["version"] >= current["version"]:
        raise PlanBuildError("target_not_earlier", "a rollback restores an earlier version")
    if pshots.media_sha256(target) == pshots.media_sha256(current):
        raise PlanBuildError("already_current", "that version's video is already current")
    version = _next_version(current)
    new = {
        "schema": current["schema"],
        "schema_version": current["schema_version"],
        "export": copy.deepcopy(current["export"]),
        "version": version,
        "parent_version": current["version"],
        "rollback_of": target["version"],
        "created": {"actor": actor, "at": at, "reason": "rollback"},
        "media": copy.deepcopy(target["media"]),
        "product": copy.deepcopy(target["product"]),
    }
    return _checked(new, "invalid_plan")


# --------------------------------------------------------------------------- #
# comparison
# --------------------------------------------------------------------------- #

def diff(before: dict, after: dict) -> PlanDiff:
    """What changed between two versions of one export's media."""
    old = {shot["scene_id"]: shot for shot in before["media"]["shots"]}
    new = {shot["scene_id"]: shot for shot in after["media"]["shots"]}
    common = [identity for identity in new if identity in old]
    changed = tuple(identity for identity in common
                    if pshots.canonical_json(old[identity]["picture"])
                    != pshots.canonical_json(new[identity]["picture"]))
    timeline_changed = (
        before["media"]["clock"] != after["media"]["clock"]
        or [(s["scene_id"], s["samples"], s["frames"]) for s in before["media"]["shots"]]
        != [(s["scene_id"], s["samples"], s["frames"]) for s in after["media"]["shots"]])
    media = (before["media"], after["media"])
    return PlanDiff(
        changed_scenes=changed,
        added_scenes=tuple(identity for identity in new if identity not in old),
        removed_scenes=tuple(identity for identity in old if identity not in new),
        timeline_changed=timeline_changed,
        audio_changed=media[0]["audio"] != media[1]["audio"],
        captions_changed=media[0]["captions"] != media[1]["captions"],
        overlay_changed=media[0]["overlay"] != media[1]["overlay"],
        canvas_changed=media[0]["canvas"] != media[1]["canvas"],
        profile_changed=media[0]["profile"] != media[1]["profile"],
        media_identical=pshots.media_sha256(before) == pshots.media_sha256(after),
    )


# --------------------------------------------------------------------------- #
# the retained-inputs shape older renders wrote
# --------------------------------------------------------------------------- #

def _state(value) -> str:
    state = str(value or "unknown").strip().lower()
    if state not in pshots.VERIFICATION_STATES:
        raise PlanBuildError("verification_state_unknown", f"unknown verification state {value!r}")
    return state


def legacy_export_spec(payload: Mapping, *, asset_id: str, job_id: str | None,
                       source_sha256: Mapping[str, str], mix_sha256: str, mix_channels: int,
                       overlay: Mapping, captions: Mapping, caption_source: str,
                       caption_timings_sha256: str | None, script_sha256: str | None,
                       audio_provenance_sha256: str | None, actor: str, at: str) -> ExportSpec:
    """An ExportSpec from the `render_inputs.save` payload shape.

    Times in that payload are floats. Each is read through its shortest
    decimal spelling (`repr`) and rounded half up into samples, milliseconds
    or microseconds - once, here, so no float reaches the plan. Content hashes
    are supplied by the caller: this module never opens a file.
    """
    shots = []
    for entry in payload.get("shots") or []:
        credit = entry.get("provenance") or {}
        path = entry.get("path")
        if path not in source_sha256:
            raise PlanBuildError("source_unknown", "a shot's source file has no content hash")
        generated = (credit.get("provider") == "rshorts-generated"
                     or str(credit.get("asset_id") or "").startswith("gradient-"))
        still = os.path.splitext(str(path))[1].lower() in STILL_SUFFIXES
        kind = "card" if generated else "image" if still else "video"
        shots.append(ShotSpec(
            beat=int(credit.get("beat") or 0),
            shot=int(credit.get("shot") or 1),
            milliseconds=pshots.decimal_to_int(repr(float(entry.get("seconds") or 0.0)), 1000),
            source_sha256=source_sha256[path],
            source_kind=kind,
            in_us=0 if kind == "image"
            else pshots.decimal_to_int(repr(float(entry.get("start") or 0.0)), 1_000_000),
            fill="hold" if kind == "image" else "loop",
            provenance_sha256=provenance_sha256(credit),
            verification_state=_state(credit.get("verificationState"))))
    beats = tuple(pshots.decimal_to_int(repr(float(seconds)), pshots.SAMPLE_RATE)
                  for seconds in payload.get("durations") or [])
    return ExportSpec(
        asset_id=asset_id, job_id=job_id, beat_samples=beats, shots=tuple(shots),
        mix_sha256=mix_sha256, mix_channels=mix_channels, overlay=overlay, captions=captions,
        caption_source=caption_source, caption_timings_sha256=caption_timings_sha256,
        script_sha256=script_sha256, audio_provenance_sha256=audio_provenance_sha256,
        actor=actor, at=at)
