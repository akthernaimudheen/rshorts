"""A valid EditPlan built from pshots primitives alone, for the pshots tests.

Not a test module (no test_ prefix). Deliberately independent of edit_plan.py,
so a builder bug cannot make the engine's own tests pass or fail.

The timeline is the four shots measured on 2026-09-15: 3.32, 4.32, 2.72 and
2.72 seconds of narration, the last two cut from one beat.
"""

import copy
import hashlib

import pshots

RATE = pshots.FrameRate(30, 1)
BOUNDARIES = (0, 159_360, 366_720, 497_280, 627_840)       # cumulative samples at 48 kHz
IDENTITIES = ((1, 1), (2, 1), (3, 1), (3, 2))
ASSET_ID = "4b1e2c3d-0000-4000-8000-00000000a001"
JOB_ID = "0b1f0000-0000-4000-8000-00000000b002"
USER = "user:9c0d0000-0000-4000-8000-00000000c003"


def hexid(label: str) -> str:
    """A deterministic, obviously fake 64-hex hash."""
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


def canvas() -> dict:
    return {"width": 1080, "height": 1920, "sar": {"num": 1, "den": 1},
            "pix_fmt": "yuv420p", "fps": RATE.as_mapping()}


def valid_plan() -> dict:
    cuts = pshots.cut_frames(BOUNDARIES, RATE)
    frame_count = cuts[-1]
    shots, scenes = [], {}
    for index, (beat, number) in enumerate(IDENTITIES):
        identity = pshots.scene_id(beat, number)
        shot = {
            "scene_id": identity, "beat": beat, "shot": number,
            "samples": [BOUNDARIES[index], BOUNDARIES[index + 1]],
            "frames": [cuts[index], cuts[index + 1]],
            "picture": {
                "source": {"sha256": hexid(f"source-{identity}"), "kind": "video",
                           "in_us": 0, "fill": "loop"},
                "motion": {"kind": "ken_burns",
                           "direction": "push_in" if index % 2 == 0 else "pull_out",
                           "zoom_per_frame_ppm": 800, "zoom_limit_ppm": 1_150_000},
                "conform_version": 1,
            },
        }
        shot["picture"]["conform_key"] = pshots.conform_key(shot, canvas())
        shots.append(shot)
        scenes[identity] = {"provenance_sha256": hexid(f"provenance-{identity}"),
                            "introduced_in": 1, "decision": "pipeline",
                            "verification_state": "verified"}
    return {
        "schema": "ptshort.editplan", "schema_version": 1,
        "export": {"asset_id": ASSET_ID, "job_id": JOB_ID},
        "version": 1, "parent_version": None, "rollback_of": None,
        "created": {"actor": USER, "at": "2026-09-15T10:02:11Z", "reason": "initial"},
        "media": {
            "canvas": canvas(),
            "clock": {"sample_rate": 48_000, "total_samples": BOUNDARIES[-1],
                      "frame_count": frame_count, "range": "half_open",
                      "rounding": "cumulative_half_up_v1"},
            "shots": shots,
            "overlay": {"kind": "band", "spec_sha256": hexid("overlay")},
            "audio": {"mix_sha256": hexid("mix"),
                      "samples": pshots.audio_samples_for_frames(frame_count, RATE),
                      "sample_rate": 48_000, "channels": 1},
            "captions": {"kind": "ass_burn", "ass_sha256": hexid("ass"),
                         "font_set_sha256": hexid("fonts")},
            "profile": {"name": "ptshort_vertical_h264", "version": 1},
        },
        "product": {
            "script_sha256": hexid("script"),
            "scenes": scenes,
            "audio": {"provenance_sha256": hexid("music-credit"), "introduced_in": 1},
            "captions": {"timings_sha256": hexid("timings"), "source": "whisper",
                         "introduced_in": 1},
        },
    }


def rekey(plan: dict) -> dict:
    """Recompute every conform_key after a test edits a shot on purpose."""
    for shot in plan["media"]["shots"]:
        shot["picture"]["conform_key"] = pshots.conform_key(shot, plan["media"]["canvas"])
    return plan


def mutated(edit) -> dict:
    plan = copy.deepcopy(valid_plan())
    edit(plan)
    return plan
