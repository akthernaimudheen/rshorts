"""validation.py — `validate_plan`: can this EditPlan be rendered, and if not, why.

FIRST-PARTY MODULE (Pshots P0). The rules are docs/pshots/EDITPLAN_V1.md.

Pure and total. No I/O, and it never raises: every problem comes back as
(code, path, message), so a caller can log it, test for it or refuse a job with
it. A bug in here reports `plan.validator_error` instead of letting an
unchecked plan through, and a plan with any problem gets no media hash - an
invalid plan must not have a name something could render under.
"""

from dataclasses import dataclass

from . import schema as S
from .canonical import CanonicalError, canonical_sha256, check_canonical
from .timebase import (ALLOWED_SAMPLE_RATES, FrameRate, TimebaseError,
                       audio_samples_for_frames, end_frame, interior_cut)

PROBLEM_CODES = frozenset({
    "plan.not_object", "plan.wrong_type", "plan.missing_field", "plan.unknown_field",
    "plan.float_forbidden", "plan.not_canonical", "plan.schema_unsupported",
    "plan.version_invalid", "plan.parent_invalid", "plan.created_invalid",
    "plan.id_invalid", "plan.hash_invalid", "plan.enum_invalid",
    "plan.canvas_invalid", "plan.frame_rate_unsupported",
    "plan.sample_rate_unsupported", "plan.clock_invalid",
    "plan.frame_count_mismatch", "plan.too_long", "plan.shots_empty",
    "plan.too_many_shots", "plan.scene_id_invalid", "plan.scene_id_duplicate",
    "plan.scene_order_invalid", "plan.samples_invalid", "plan.range_empty",
    "plan.range_gap", "plan.range_overlap", "plan.range_out_of_bounds",
    "plan.cut_mismatch", "plan.source_invalid", "plan.motion_invalid",
    "plan.conform_version_unsupported", "plan.conform_key_mismatch",
    "plan.overlay_invalid", "plan.audio_mismatch", "plan.captions_invalid",
    "plan.profile_unsupported", "plan.product_mismatch", "plan.validator_error",
})

HEX = "64 lowercase hex characters"


@dataclass(frozen=True)
class Problem:
    code: str
    path: str
    message: str


@dataclass(frozen=True)
class PlanCheck:
    ok: bool
    problems: tuple
    media_sha256: str | None
    frame_count: int | None

    def codes(self) -> frozenset:
        return frozenset(problem.code for problem in self.problems)


def validate_plan(plan) -> PlanCheck:
    checker = _Checker()
    try:
        checker.plan(plan)
    except Exception as exc:                       # noqa: BLE001 - total by contract
        checker.add("plan.validator_error", "$",
                    f"the validator failed ({type(exc).__name__}); the plan is not accepted")
    if checker.problems:
        return PlanCheck(False, tuple(checker.problems), None, None)
    return PlanCheck(True, (), canonical_sha256(plan["media"]),
                     plan["media"]["clock"]["frame_count"])


class _Checker:
    def __init__(self):
        self.problems = []

    def add(self, code, path, message):
        self.problems.append(Problem(code, path, message))

    # ------------------------------------------------------------------ shapes

    def fields(self, value, path, names):
        """An object with exactly `names`. Returns it, or None when not an object."""
        if not isinstance(value, dict):
            self.add("plan.wrong_type", path, "expected an object")
            return None
        for name in names:
            if name not in value:
                self.add("plan.missing_field", f"{path}.{name}", "required field is missing")
        for name in sorted(set(value) - set(names)):
            self.add("plan.unknown_field", f"{path}.{name}", "not a schema v1 field")
        return value

    def integer(self, holder, name, path, *, low=None, high=None, code):
        if holder is None or name not in holder:
            return None
        value = holder[name]
        where = f"{path}.{name}"
        if type(value) is not int:
            self.add("plan.wrong_type", where, "expected an integer")
            return None
        if (low is not None and value < low) or (high is not None and value > high):
            bounds = (f"between {low} and {high}" if low is not None and high is not None
                      else f"at least {low}" if low is not None else f"at most {high}")
            self.add(code, where, f"is {value}; must be {bounds}")
            return None
        return value

    def choice(self, holder, name, path, allowed, code):
        if holder is None or name not in holder:
            return None
        value = holder[name]
        if not isinstance(value, str) or value not in allowed:
            self.add(code, f"{path}.{name}", f"must be one of: {', '.join(sorted(allowed))}")
            return None
        return value

    def pattern(self, holder, name, path, regex, code, what, *, nullable=False):
        if holder is None or name not in holder:
            return None
        value = holder[name]
        if value is None and nullable:
            return None
        if not isinstance(value, str) or not regex.fullmatch(value):
            self.add(code, f"{path}.{name}", f"must be {what}" + (" or null" if nullable else ""))
            return None
        return value

    def pair(self, holder, name, path, code):
        if holder is None or name not in holder:
            return None
        value = holder[name]
        if (not isinstance(value, list) or len(value) != 2
                or any(type(item) is not int for item in value)):
            self.add(code, f"{path}.{name}", "must be a [start, end] pair of integers")
            return None
        return value[0], value[1]

    # -------------------------------------------------------------------- plan

    def plan(self, plan):
        if not isinstance(plan, dict):
            self.add("plan.not_object", "$", "an EditPlan is a JSON object")
            return
        try:
            check_canonical(plan)
        except CanonicalError as exc:
            self.add(exc.code, exc.path, exc.message)
            return
        self.fields(plan, "$", S.TOP_FIELDS)
        version_number = plan.get("schema_version")
        if (plan.get("schema") != S.SCHEMA_NAME or type(version_number) is not int
                or version_number != S.SCHEMA_VERSION):
            # A newer schema is not read at all: guessing at its meaning is how
            # an old engine renders a new plan wrongly.
            self.add("plan.schema_unsupported", "$.schema_version",
                     f"only {S.SCHEMA_NAME} version {S.SCHEMA_VERSION} is supported")
            return
        if "export" in plan:
            self.export(plan["export"])
        version = self.lineage(plan)
        scene_ids, captions_kind = None, None
        if "media" in plan:
            scene_ids, captions_kind = self.media(plan["media"])
        if "product" in plan:
            self.product(plan["product"], scene_ids, version, captions_kind)

    def export(self, value):
        holder = self.fields(value, "$.export", ("asset_id", "job_id"))
        self.pattern(holder, "asset_id", "$.export", S.UUID_PATTERN, "plan.id_invalid", "a lowercase UUID")
        self.pattern(holder, "job_id", "$.export", S.UUID_PATTERN, "plan.id_invalid",
                     "a lowercase UUID", nullable=True)

    def lineage(self, plan):
        version = self.integer(plan, "version", "$", low=1, code="plan.version_invalid")
        created = None
        reason = None
        if "created" in plan:
            created = self.fields(plan["created"], "$.created", ("actor", "at", "reason"))
            self.pattern(created, "actor", "$.created", S.ACTOR_PATTERN, "plan.created_invalid",
                         "user:<uuid>, admin:<uuid> or system:<name>")
            self.pattern(created, "at", "$.created", S.TIMESTAMP_PATTERN, "plan.created_invalid",
                         "a UTC timestamp like 2026-09-15T10:02:11Z")
            reason = self.choice(created, "reason", "$.created", S.REASONS, "plan.created_invalid")
        parent = plan.get("parent_version")
        rollback_of = plan.get("rollback_of")
        for name, value in (("parent_version", parent), ("rollback_of", rollback_of)):
            if value is not None and type(value) is not int:
                self.add("plan.wrong_type", f"$.{name}", "expected an integer or null")
        if version is None:
            return None
        if version == 1:
            if parent is not None:
                self.add("plan.parent_invalid", "$.parent_version", "version 1 has no parent")
            if reason is not None and reason != "initial":
                self.add("plan.created_invalid", "$.created.reason", "version 1 is always the initial render")
        else:
            if type(parent) is not int or not 1 <= parent < version:
                self.add("plan.parent_invalid", "$.parent_version",
                         f"version {version} must name an earlier version as its parent")
            if reason == "initial":
                self.add("plan.created_invalid", "$.created.reason",
                         "only version 1 is an initial render")
        if reason == "rollback":
            if type(rollback_of) is not int or not 1 <= rollback_of < version:
                self.add("plan.parent_invalid", "$.rollback_of",
                         "a rollback must name the earlier version it restores")
        elif rollback_of is not None:
            self.add("plan.parent_invalid", "$.rollback_of", "only a rollback sets rollback_of")
        return version

    # ------------------------------------------------------------------- media

    def media(self, value):
        holder = self.fields(value, "$.media", S.MEDIA_FIELDS)
        if holder is None:
            return None, None
        rate, canvas_ok = (None, False)
        if "canvas" in holder:
            rate, canvas_ok = self.canvas(holder["canvas"])
        clock = self.clock(holder["clock"], rate) if "clock" in holder else None
        scene_ids = None
        if "shots" in holder:
            scene_ids = self.shots(holder["shots"], holder["canvas"] if canvas_ok else None,
                                   rate, clock)
        if "overlay" in holder:
            self.overlay(holder["overlay"])
        if "audio" in holder:
            self.audio(holder["audio"], clock, rate)
        captions_kind = self.captions(holder["captions"]) if "captions" in holder else None
        if "profile" in holder:
            self.profile(holder["profile"])
        return scene_ids, captions_kind

    def canvas(self, value):
        path = "$.media.canvas"
        start = len(self.problems)
        holder = self.fields(value, path, ("width", "height", "sar", "pix_fmt", "fps"))
        for name in ("width", "height"):
            size = self.integer(holder, name, path, low=16, high=4096, code="plan.canvas_invalid")
            if size is not None and size % 2:
                self.add("plan.canvas_invalid", f"{path}.{name}", "must be even for 4:2:0 video")
        if holder is not None and "sar" in holder:
            sar = self.fields(holder["sar"], f"{path}.sar", ("num", "den"))
            self.integer(sar, "num", f"{path}.sar", low=1, high=65535, code="plan.canvas_invalid")
            self.integer(sar, "den", f"{path}.sar", low=1, high=65535, code="plan.canvas_invalid")
        self.choice(holder, "pix_fmt", path, S.PIXEL_FORMATS, "plan.canvas_invalid")
        rate = None
        if holder is not None and "fps" in holder:
            fps = self.fields(holder["fps"], f"{path}.fps", ("num", "den"))
            if fps is not None and "num" in fps and "den" in fps:
                try:
                    rate = FrameRate(fps["num"], fps["den"])
                except TimebaseError as exc:
                    self.add("plan.frame_rate_unsupported", f"{path}.fps", str(exc))
        return rate, len(self.problems) == start

    def clock(self, value, rate):
        path = "$.media.clock"
        holder = self.fields(value, path,
                             ("sample_rate", "total_samples", "frame_count", "range", "rounding"))
        sample_rate = None
        if holder is not None and "sample_rate" in holder:
            candidate = holder["sample_rate"]
            if type(candidate) is not int or candidate not in ALLOWED_SAMPLE_RATES:
                self.add("plan.sample_rate_unsupported", f"{path}.sample_rate",
                         f"must be one of: {', '.join(str(r) for r in sorted(ALLOWED_SAMPLE_RATES))}")
            else:
                sample_rate = candidate
        total = self.integer(holder, "total_samples", path, low=1, code="plan.clock_invalid")
        frame_count = self.integer(holder, "frame_count", path, low=1, code="plan.clock_invalid")
        self.choice(holder, "range", path, {S.RANGE_CONVENTION}, "plan.clock_invalid")
        self.choice(holder, "rounding", path, {S.ROUNDING_RULE}, "plan.clock_invalid")
        if rate is None or sample_rate is None or total is None or frame_count is None:
            return None
        expected = end_frame(total, rate, sample_rate)
        if frame_count != expected:
            self.add("plan.frame_count_mismatch", f"{path}.frame_count",
                     f"is {frame_count}; {total} samples at {rate} fps need {expected} frames")
            return None
        if frame_count * rate.den > S.MAX_SECONDS * rate.num:
            self.add("plan.too_long", f"{path}.frame_count",
                     f"{frame_count} frames is longer than {S.MAX_SECONDS} seconds")
            return None
        return sample_rate, total, frame_count

    def shots(self, value, canvas, rate, clock):
        path = "$.media.shots"
        if not isinstance(value, list):
            self.add("plan.wrong_type", path, "expected a list of shots")
            return None
        if not value:
            self.add("plan.shots_empty", path, "a plan has at least one shot")
            return []
        if len(value) > S.MAX_SHOTS:
            self.add("plan.too_many_shots", path,
                     f"{len(value)} shots; at most {S.MAX_SHOTS} are allowed")
        sample_rate, total, frame_count = clock if clock else (None, None, None)
        last = len(value) - 1
        scene_ids, seen = [], set()
        previous_identity = previous_samples_end = previous_frames_end = None

        for index, shot in enumerate(value):
            where = f"{path}[{index}]"
            before = len(self.problems)
            holder = self.fields(shot, where, S.SHOT_FIELDS)
            if holder is None:
                previous_identity = previous_samples_end = previous_frames_end = None
                continue

            beat = self.integer(holder, "beat", where, low=1, high=999, code="plan.scene_id_invalid")
            number = self.integer(holder, "shot", where, low=1, high=99, code="plan.scene_id_invalid")
            identity = self.pattern(holder, "scene_id", where, S.SCENE_ID_PATTERN,
                                    "plan.scene_id_invalid", "beat:shot, for example 3:2")
            if identity is not None:
                if beat is not None and number is not None and identity != S.scene_id(beat, number):
                    self.add("plan.scene_id_invalid", f"{where}.scene_id",
                             f"{identity} does not match beat {beat}, shot {number}")
                if identity in seen:
                    self.add("plan.scene_id_duplicate", f"{where}.scene_id", f"{identity} appears twice")
                seen.add(identity)
                scene_ids.append(identity)

            if beat is not None and number is not None:
                if index == 0:
                    if (beat, number) != (1, 1):
                        self.add("plan.scene_order_invalid", where, "the first shot is 1:1")
                elif previous_identity is not None:
                    previous_beat, previous_shot = previous_identity
                    follows = ((beat == previous_beat and number == previous_shot + 1)
                               or (beat == previous_beat + 1 and number == 1))
                    if not follows:
                        self.add("plan.scene_order_invalid", where,
                                 f"{beat}:{number} cannot follow {previous_beat}:{previous_shot}")
                previous_identity = (beat, number)
            else:
                previous_identity = None

            samples = self.pair(holder, "samples", where, "plan.samples_invalid")
            if samples is not None:
                sample_start, sample_end = samples
                if not 0 <= sample_start < sample_end:
                    self.add("plan.samples_invalid", f"{where}.samples", "start must be before end")
                expected_start = 0 if index == 0 else previous_samples_end
                if expected_start is not None and sample_start != expected_start:
                    self.add("plan.samples_invalid", f"{where}.samples",
                             f"starts at sample {sample_start}; the timeline is at {expected_start}")
                if index == last and total is not None and sample_end != total:
                    self.add("plan.samples_invalid", f"{where}.samples",
                             f"the last shot ends at sample {sample_end}, not total_samples {total}")
            previous_samples_end = samples[1] if samples is not None else None

            frames = self.pair(holder, "frames", where, "plan.wrong_type")
            if frames is not None:
                frame_start, frame_end = frames
                if frame_end <= frame_start:
                    self.add("plan.range_empty", f"{where}.frames", "a shot is at least one frame long")
                if index == 0 and frame_start != 0:
                    self.add("plan.range_gap", f"{where}.frames", "the first shot starts at frame 0")
                elif index > 0 and previous_frames_end is not None:
                    if frame_start > previous_frames_end:
                        self.add("plan.range_gap", f"{where}.frames",
                                 f"starts at {frame_start}; the previous shot ends at {previous_frames_end}")
                    elif frame_start < previous_frames_end:
                        self.add("plan.range_overlap", f"{where}.frames",
                                 f"starts at {frame_start}; the previous shot ends at {previous_frames_end}")
                if index == last and frame_count is not None and frame_end != frame_count:
                    self.add("plan.range_out_of_bounds", f"{where}.frames",
                             f"the last shot ends at {frame_end}, not frame_count {frame_count}")
            previous_frames_end = frames[1] if frames is not None else None

            if samples is not None and frames is not None and clock is not None \
                    and samples[0] >= 0 and samples[1] > samples[0]:
                expected_frames = (
                    0 if index == 0 else interior_cut(samples[0], rate, sample_rate),
                    end_frame(total, rate, sample_rate) if index == last
                    else interior_cut(samples[1], rate, sample_rate))
                if tuple(frames) != expected_frames:
                    self.add("plan.cut_mismatch", f"{where}.frames",
                             f"samples {list(samples)} cut at frames {list(expected_frames)}, "
                             f"not {list(frames)}")

            if "picture" in holder:
                well_formed = self.picture(holder["picture"], f"{where}.picture")
                if well_formed and canvas is not None and len(self.problems) == before:
                    expected_key = S.conform_key(holder, canvas)
                    if holder["picture"]["conform_key"] != expected_key:
                        self.add("plan.conform_key_mismatch", f"{where}.picture.conform_key",
                                 "does not name this shot's source, motion, length and canvas")
        return scene_ids

    def picture(self, value, path):
        start = len(self.problems)
        holder = self.fields(value, path, ("conform_key", "source", "motion", "conform_version"))
        self.pattern(holder, "conform_key", path, S.SHA256_PATTERN, "plan.hash_invalid", HEX)
        if holder is not None and "conform_version" in holder:
            version = holder["conform_version"]
            if type(version) is not int or version != S.CONFORM_VERSION:
                self.add("plan.conform_version_unsupported", f"{path}.conform_version",
                         f"only conform version {S.CONFORM_VERSION} is supported")
        if holder is not None and "source" in holder:
            where = f"{path}.source"
            source = self.fields(holder["source"], where, ("sha256", "kind", "in_us", "fill"))
            self.pattern(source, "sha256", where, S.SHA256_PATTERN, "plan.hash_invalid", HEX)
            kind = self.choice(source, "kind", where, S.SOURCE_KINDS, "plan.source_invalid")
            in_us = self.integer(source, "in_us", where, low=0, high=S.MAX_IN_US, code="plan.source_invalid")
            fill = self.choice(source, "fill", where, S.FILLS, "plan.source_invalid")
            if kind is not None and fill is not None and fill not in S.FILL_POLICIES[kind]:
                self.add("plan.source_invalid", f"{where}.fill",
                         f"a {kind} source uses fill {' or '.join(sorted(S.FILL_POLICIES[kind]))}")
            if kind == "image" and in_us not in (None, 0):
                self.add("plan.source_invalid", f"{where}.in_us", "an image has no in-point")
        if holder is not None and "motion" in holder:
            where = f"{path}.motion"
            motion = self.fields(holder["motion"], where,
                                 ("kind", "direction", "zoom_per_frame_ppm", "zoom_limit_ppm"))
            self.choice(motion, "kind", where, S.MOTION_KINDS, "plan.motion_invalid")
            self.choice(motion, "direction", where, S.MOTION_DIRECTIONS, "plan.motion_invalid")
            self.integer(motion, "zoom_per_frame_ppm", where, low=S.ZOOM_PER_FRAME_PPM[0],
                         high=S.ZOOM_PER_FRAME_PPM[1], code="plan.motion_invalid")
            self.integer(motion, "zoom_limit_ppm", where, low=S.ZOOM_LIMIT_PPM[0],
                         high=S.ZOOM_LIMIT_PPM[1], code="plan.motion_invalid")
        return len(self.problems) == start

    def overlay(self, value):
        path = "$.media.overlay"
        if not isinstance(value, dict):
            self.add("plan.wrong_type", path, "expected an object")
            return
        kind = value.get("kind")
        if not isinstance(kind, str) or kind not in S.OVERLAY_KINDS:
            self.add("plan.overlay_invalid", f"{path}.kind",
                     f"must be one of: {', '.join(sorted(S.OVERLAY_KINDS))}")
            return
        holder = self.fields(value, path, ("kind",) if kind == "none" else ("kind", "spec_sha256"))
        if kind != "none":
            self.pattern(holder, "spec_sha256", path, S.SHA256_PATTERN, "plan.hash_invalid", HEX)

    def captions(self, value):
        path = "$.media.captions"
        if not isinstance(value, dict):
            self.add("plan.wrong_type", path, "expected an object")
            return None
        kind = value.get("kind")
        if not isinstance(kind, str) or kind not in S.CAPTION_KINDS:
            self.add("plan.captions_invalid", f"{path}.kind",
                     f"must be one of: {', '.join(sorted(S.CAPTION_KINDS))}")
            return None
        holder = self.fields(value, path,
                             ("kind",) if kind == "none" else ("kind", "ass_sha256", "font_set_sha256"))
        if kind != "none":
            self.pattern(holder, "ass_sha256", path, S.SHA256_PATTERN, "plan.hash_invalid", HEX)
            self.pattern(holder, "font_set_sha256", path, S.SHA256_PATTERN, "plan.hash_invalid", HEX)
        return kind

    def audio(self, value, clock, rate):
        path = "$.media.audio"
        holder = self.fields(value, path, ("mix_sha256", "samples", "sample_rate", "channels"))
        self.pattern(holder, "mix_sha256", path, S.SHA256_PATTERN, "plan.hash_invalid", HEX)
        samples = self.integer(holder, "samples", path, low=1, code="plan.audio_mismatch")
        sample_rate = self.integer(holder, "sample_rate", path, low=1, code="plan.audio_mismatch")
        if holder is not None and "channels" in holder:
            channels = holder["channels"]
            if type(channels) is not int or channels not in S.AUDIO_CHANNELS:
                self.add("plan.audio_mismatch", f"{path}.channels", "must be 1 or 2")
        if clock is None or rate is None:
            return
        clock_rate, _total, frame_count = clock
        if sample_rate is not None and sample_rate != clock_rate:
            self.add("plan.audio_mismatch", f"{path}.sample_rate",
                     f"is {sample_rate}; the clock runs at {clock_rate}")
        expected = audio_samples_for_frames(frame_count, rate, clock_rate)
        if samples is not None and samples != expected:
            self.add("plan.audio_mismatch", f"{path}.samples",
                     f"is {samples}; {frame_count} frames need exactly {expected} samples")

    def profile(self, value):
        path = "$.media.profile"
        holder = self.fields(value, path, ("name", "version"))
        if holder is None or "name" not in holder or "version" not in holder:
            return
        name, version = holder["name"], holder["version"]
        if not isinstance(name, str) or type(version) is not int or (name, version) not in S.PROFILES:
            self.add("plan.profile_unsupported", path,
                     f"supported: {', '.join(f'{n} v{v}' for n, v in sorted(S.PROFILES))}")

    # ----------------------------------------------------------------- product

    def introduced(self, holder, path, version):
        value = self.integer(holder, "introduced_in", path, low=1, code="plan.product_mismatch")
        if value is not None and version is not None and value > version:
            self.add("plan.product_mismatch", f"{path}.introduced_in",
                     f"version {value} is after this plan's version {version}")

    def product(self, value, scene_ids, version, captions_kind):
        path = "$.product"
        holder = self.fields(value, path, ("script_sha256", "scenes", "audio", "captions"))
        if holder is None:
            return
        self.pattern(holder, "script_sha256", path, S.SHA256_PATTERN, "plan.hash_invalid", HEX,
                     nullable=True)
        if "scenes" in holder:
            scenes = holder["scenes"]
            if not isinstance(scenes, dict):
                self.add("plan.wrong_type", f"{path}.scenes", "expected an object keyed by scene_id")
            else:
                if scene_ids is not None:
                    for identity in scene_ids:
                        if identity not in scenes:
                            self.add("plan.product_mismatch", f"{path}.scenes",
                                     f"no product entry for scene {identity}")
                    for identity in sorted(set(scenes) - set(scene_ids)):
                        self.add("plan.product_mismatch", f"{path}.scenes.{identity}",
                                 "not a scene in media.shots")
                for identity in sorted(scenes):
                    where = f"{path}.scenes.{identity}"
                    entry = self.fields(scenes[identity], where, ("provenance_sha256", "introduced_in",
                                                                  "decision", "verification_state"))
                    self.pattern(entry, "provenance_sha256", where, S.SHA256_PATTERN,
                                 "plan.hash_invalid", HEX)
                    self.introduced(entry, where, version)
                    decision = self.choice(entry, "decision", where, S.DECISIONS, "plan.enum_invalid")
                    state = self.choice(entry, "verification_state", where, S.VERIFICATION_STATES,
                                        "plan.enum_invalid")
                    if decision == "replaced" and state is not None and state != "verified":
                        # The line that must never be crossed: a creator's
                        # replacement is only ever footage that passed.
                        self.add("plan.product_mismatch", f"{where}.verification_state",
                                 "a replaced scene must be verified")
        if "audio" in holder:
            where = f"{path}.audio"
            audio = self.fields(holder["audio"], where, ("provenance_sha256", "introduced_in"))
            self.pattern(audio, "provenance_sha256", where, S.SHA256_PATTERN, "plan.hash_invalid", HEX,
                         nullable=True)
            self.introduced(audio, where, version)
        if "captions" in holder:
            where = f"{path}.captions"
            captions = self.fields(holder["captions"], where, ("timings_sha256", "source", "introduced_in"))
            timings = self.pattern(captions, "timings_sha256", where, S.SHA256_PATTERN,
                                   "plan.hash_invalid", HEX, nullable=True)
            source = self.choice(captions, "source", where, S.CAPTION_SOURCES, "plan.enum_invalid")
            self.introduced(captions, where, version)
            if captions is not None and source is not None and captions_kind is not None:
                if captions_kind == "ass_burn" and (source == "none" or timings is None):
                    self.add("plan.product_mismatch", where,
                             "burned captions record their timings and where they came from")
                if captions_kind == "none" and (source != "none" or captions.get("timings_sha256") is not None):
                    self.add("plan.product_mismatch", where, "a plan without captions has no caption timings")
