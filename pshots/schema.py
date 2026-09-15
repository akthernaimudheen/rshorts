"""schema.py — EditPlan schema v1: its vocabulary and the hashes that name media.

FIRST-PARTY MODULE (Pshots P0). docs/pshots/EDITPLAN_V1.md is normative; this
is the same thing in a form code can hold. Plans are plain canonical-JSON
dicts, checked by `validate_plan` - there is deliberately no second, parallel
object model to drift away from the wire format.
"""

import re

from .canonical import canonical_sha256

SCHEMA_NAME = "ptshort.editplan"
SCHEMA_VERSION = 1

RANGE_CONVENTION = "half_open"
ROUNDING_RULE = "cumulative_half_up_v1"

MAX_SHOTS = 64
MAX_SECONDS = 180
MAX_IN_US = 6 * 3600 * 1_000_000        # a source in-point beyond six hours is a bug

CONFORM_VERSION = 1
CONFORM_DOMAIN = "ptshort.conform/1"

PROFILES = frozenset({("ptshort_vertical_h264", 1)})
PIXEL_FORMATS = frozenset({"yuv420p"})

SOURCE_KINDS = frozenset({"video", "image", "card"})
FILL_POLICIES = {
    "video": frozenset({"loop", "error"}),
    "card": frozenset({"loop", "error"}),
    # A still has no timeline to run out of; it is held.
    "image": frozenset({"hold"}),
}
FILLS = frozenset().union(*FILL_POLICIES.values())

MOTION_KINDS = frozenset({"ken_burns"})
MOTION_DIRECTIONS = frozenset({"push_in", "pull_out"})
ZOOM_PER_FRAME_PPM = (1, 100_000)
ZOOM_LIMIT_PPM = (1_000_000, 2_000_000)

OVERLAY_KINDS = frozenset({"none", "band", "floating"})
CAPTION_KINDS = frozenset({"none", "ass_burn"})
CAPTION_SOURCES = frozenset({"whisper", "estimated", "none"})
AUDIO_CHANNELS = frozenset({1, 2})

REASONS = frozenset({"initial", "scene_fix", "rollback"})
DECISIONS = frozenset({"pipeline", "replaced", "accepted"})
# scene_vision's verdict states, plus "unknown" for exports rendered before
# verification recorded one.
VERIFICATION_STATES = frozenset({"verified", "rejected", "uninspected", "unknown"})

TOP_FIELDS = ("schema", "schema_version", "export", "version", "parent_version",
              "rollback_of", "created", "media", "product")
MEDIA_FIELDS = ("canvas", "clock", "shots", "overlay", "audio", "captions", "profile")
SHOT_FIELDS = ("scene_id", "beat", "shot", "samples", "frames", "picture")

SCENE_ID_PATTERN = re.compile(r"[1-9][0-9]{0,2}:[1-9][0-9]?")
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
UUID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ACTOR_PATTERN = re.compile(
    r"(?:user|admin):[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|system:[a-z][a-z_]{0,39}")
TIMESTAMP_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def scene_id(beat: int, shot: int) -> str:
    """PromptToShort's existing scene identity, exactly as scene_review keys it."""
    return f"{int(beat)}:{int(shot)}"


def media_sha256(plan) -> str:
    """The render's identity: the hash of what the engine reads, and nothing else.
    Two plans with the same media hash describe the same video."""
    return canonical_sha256(plan["media"])


def plan_sha256(plan) -> str:
    """The document's identity, including lineage and product references."""
    return canonical_sha256(plan)


def conform_key(shot, canvas) -> str:
    """Name of one shot's conformed picture segment.

    Everything that changes the segment's pixels, and nothing that doesn't: the
    source, its in-point and fill, the motion, the canvas and the shot's LENGTH.
    Not its position - a shot that moves along the timeline keeps its segment.
    Call on a validated shot.
    """
    picture = shot["picture"]
    start, end = shot["frames"]
    return canonical_sha256({
        "domain": CONFORM_DOMAIN,
        "canvas": canvas,
        "conform_version": picture["conform_version"],
        "frame_count": end - start,
        "motion": picture["motion"],
        "source": picture["source"],
    })
