"""_verify.py — does a file satisfy its EditPlan. PRIVATE to pshots; `pshots.verify` is the API.

Every gate is a named Check. Media problems are reported, never raised: a
verifier that throws on a bad file cannot say which rule the file broke.

The frame gates are P0's cadence contract applied to real decoded timestamps:
exact frame count, every frame within half a frame of its index at the PLAN's
rate. `avg_frame_rate` and `r_frame_rate` are recorded as diagnostics only.
"""

import os
from fractions import Fraction

from . import _inputs, _media, _profile
from ._types import VerifyResult
from .cadence import Check, evaluate_cadence
from .timebase import FrameRate

ERROR = "error"
WARNING = "warning"


def _decimal(value):
    try:
        return Fraction(str(value))
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def shot_ranges(tools, control, output, media, segments) -> tuple:
    """Each shot's first and last output frame belongs to that shot's segment
    and not its neighbour's. Returns (passed, detail, notes)."""
    shots = media["shots"]
    wanted = {shot["scene_id"] for shot in shots}
    if set(segments) != wanted:
        return False, "a segment for every scene", {"missing": sorted(wanted - set(segments))}
    size = _profile.THUMBNAIL
    indices = []
    for shot in shots:
        indices += [shot["frames"][0], shot["frames"][1] - 1]
    out = _media.grey_frames(tools, output, indices, control, "verify:ranges", size)
    heads, tails = [], []
    for shot in shots:
        length = shot["frames"][1] - shot["frames"][0]
        frames = _media.grey_frames(tools, segments[shot["scene_id"]], [0, length - 1],
                                    control, f"verify:segment:{shot['scene_id']}", size)
        heads.append(frames.get(0))
        tails.append(frames.get(length - 1))

    problems, notes = [], {}
    for index, shot in enumerate(shots):
        identity, (start, end) = shot["scene_id"], shot["frames"]
        first, last = out.get(start), out.get(end - 1)
        if first is None or last is None or heads[index] is None or tails[index] is None:
            problems.append(f"{identity}: frames {start} and {end - 1} could not be read")
            continue
        own_first = _media.psnr(first, heads[index])
        own_last = _media.psnr(last, tails[index])
        notes[identity] = {"first_db": round(own_first, 2) if own_first != float("inf") else "inf",
                           "last_db": round(own_last, 2) if own_last != float("inf") else "inf"}
        if own_first < _profile.RANGE_FLOOR_DB or own_last < _profile.RANGE_FLOOR_DB:
            problems.append(f"{identity}: frames {start}-{end - 1} do not show this scene's picture")
        if index > 0 and tails[index - 1] is not None \
                and _media.psnr(heads[index], tails[index - 1]) < _profile.RANGE_AMBIGUOUS_DB:
            if own_first < _media.psnr(first, tails[index - 1]) + _profile.RANGE_MARGIN_DB:
                problems.append(f"{identity}: the cut into this scene is not at frame {start}")
        if index + 1 < len(shots) and heads[index + 1] is not None \
                and _media.psnr(tails[index], heads[index + 1]) < _profile.RANGE_AMBIGUOUS_DB:
            if own_last < _media.psnr(last, heads[index + 1]) + _profile.RANGE_MARGIN_DB:
                problems.append(f"{identity}: the cut out of this scene is not at frame {end}")
    return (not problems), "; ".join(problems) if problems else "every cut on its planned frame", notes


def verify_file(plan, output, *, tools, control, segments=None, inputs=None,
                inputs_check=None, expected_sha256=None) -> VerifyResult:
    media = plan["media"]
    canvas, clock, audio = media["canvas"], media["clock"], media["audio"]
    rate = FrameRate.from_mapping(canvas["fps"])
    checks, diagnostics = [], {}

    def add(name, passed, expected, actual, severity=ERROR):
        checks.append(Check(name, bool(passed), severity, str(expected), str(actual)))

    def result(sha=None, size=None, frames=None, deviation=None):
        return VerifyResult(
            passed=all(c.passed for c in checks if c.severity == ERROR),
            checks=tuple(checks), output_path=str(output), output_sha256=sha,
            output_bytes=size, frame_count=frames, max_deviation_ticks=deviation,
            diagnostics=diagnostics)

    if not os.path.isfile(output):
        add("output.exists", False, "a file", "missing")
        return result()
    size = os.path.getsize(output)
    add("output.exists", size > 0, "a non-empty file", f"{size} bytes")
    digest = _media.sha256_file(output)
    diagnostics["output_sha256"] = digest
    if expected_sha256 is not None:
        add("output.hash", digest == expected_sha256, expected_sha256, digest)

    code, errors = _media.decode_errors(tools, output, control, "verify:decode")
    add("output.decodes", code == 0 and not errors, "a clean decode of every stream",
        "clean" if code == 0 and not errors else (errors[-300:] or f"exit {code}"))

    info = _media.probe(tools, output, control, "verify:probe")
    if not info:
        add("output.container", False, "an MP4 with one video and one audio stream", "unreadable")
        return result(digest, size)
    streams = info.get("streams") or []
    videos = [s for s in streams if s.get("codec_type") == "video"]
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    names = str((info.get("format") or {}).get("format_name", ""))
    add("output.container", "mp4" in names.split(",") and len(videos) == 1 and len(audios) == 1,
        "mp4 with 1 video and 1 audio stream", f"{names}: {len(videos)} video, {len(audios)} audio")
    if not videos:
        return result(digest, size)
    video = videos[0]
    diagnostics["reported_avg_frame_rate"] = video.get("avg_frame_rate")
    diagnostics["reported_r_frame_rate"] = video.get("r_frame_rate")
    diagnostics["container_duration"] = (info.get("format") or {}).get("duration")

    add("output.codec",
        video.get("codec_name") == "h264" and (not audios or audios[0].get("codec_name") == "aac"),
        "h264 video, aac audio",
        f"{video.get('codec_name')} video, {audios[0].get('codec_name') if audios else 'no'} audio")
    sar = f"{canvas['sar']['num']}:{canvas['sar']['den']}"
    geometry = (video.get("width"), video.get("height"), video.get("sample_aspect_ratio", sar))
    add("output.geometry", geometry == (canvas["width"], canvas["height"], sar),
        f"{canvas['width']}x{canvas['height']} SAR {sar}", f"{geometry[0]}x{geometry[1]} SAR {geometry[2]}")
    add("output.pixel_format", video.get("pix_fmt") == canvas["pix_fmt"], canvas["pix_fmt"], video.get("pix_fmt"))

    timing = _media.video_timestamps(tools, output, control, "verify:timestamps")
    deviation = None
    frames = None
    if timing is None:
        add("output.frame_count", False, clock["frame_count"], "timestamps unreadable")
    else:
        time_base, stamps, end = timing
        frames = len(stamps)
        ticks = rate.frame_seconds / Fraction(*time_base)
        add("output.timebase", ticks.denominator == 1,
            "one frame is a whole number of ticks", f"time base {time_base[0]}/{time_base[1]}: {ticks} ticks/frame")
        report = evaluate_cadence(stamps, time_base=time_base, frame_rate=rate,
                                  expected_frames=clock["frame_count"], end_pts=end,
                                  expected_start_pts=0,
                                  reported_avg_frame_rate=video.get("avg_frame_rate"),
                                  reported_r_frame_rate=video.get("r_frame_rate"))
        checks.extend(report.checks)
        deviation = report.max_deviation_ticks
        diagnostics["frame_duration_ticks"] = report.diagnostics["frame_duration_ticks"]

    if audios:
        stream = audios[0]
        add("output.audio_stream",
            int(stream.get("sample_rate") or 0) == audio["sample_rate"]
            and int(stream.get("channels") or 0) == audio["channels"],
            f"{audio['sample_rate']} Hz x{audio['channels']}",
            f"{stream.get('sample_rate')} Hz x{stream.get('channels')}")
        audio_start, video_start = _decimal(stream.get("start_time")), _decimal(video.get("start_time"))
        slack = Fraction(_profile.AAC_FRAME_SAMPLES, audio["sample_rate"])
        add("output.audio_start",
            audio_start is not None and video_start is not None and abs(audio_start - video_start) <= slack,
            f"within {_profile.AAC_FRAME_SAMPLES} samples of the video start",
            f"audio {stream.get('start_time')}, video {video.get('start_time')}")
        delivered = _media.decoded_audio_samples(tools, output, audio["channels"], control, "verify:audio")
        diagnostics["audio_samples"] = delivered
        add("output.audio_duration",
            delivered is not None and abs(delivered - audio["samples"]) <= _profile.AAC_FRAME_SAMPLES,
            f"{audio['samples']} samples +/- {_profile.AAC_FRAME_SAMPLES}", delivered)
    else:
        add("output.audio_stream", False, "an audio stream", "none")

    if segments:
        passed, detail, notes = shot_ranges(tools, control, output, media, segments)
        diagnostics["shot_ranges"] = notes
        add("output.shot_ranges", passed, "each shot on its planned frames", detail)
    else:
        add("output.shot_ranges", False, "segments supplied", "not evaluated: no segments supplied", WARNING)

    tags = dict((info.get("format") or {}).get("tags") or {})
    for stream in streams:
        tags.update({f"stream.{key}": value for key, value in (stream.get("tags") or {}).items()})
    leaked = sorted(key for key in tags if key.split(".")[-1] in _profile.FORBIDDEN_TAGS)
    add("output.metadata", not leaked, "no creation time, encoder or location tags",
        "clean" if not leaked else ", ".join(leaked))

    if inputs_check is not None:
        checks.append(inputs_check)
    elif inputs is not None:
        checks.append(inputs_unchanged(plan, inputs))

    return result(digest, size, frames, deviation)


def inputs_unchanged(plan, inputs) -> Check:
    """Every input the plan references is still the content it pins."""
    files, font_set = _inputs.references(plan["media"])
    moved = []
    for digest in files:
        path = (inputs.artifacts or {}).get(digest)
        if not isinstance(path, str) or not os.path.isfile(path) or _media.sha256_file(path) != digest:
            moved.append(digest[:12])
    if font_set is not None:
        directory = (inputs.font_sets or {}).get(font_set)
        try:
            if not isinstance(directory, str) or _inputs.font_set_sha256(directory) != font_set:
                moved.append(f"fonts {font_set[:12]}")
        except (OSError, ValueError):
            moved.append(f"fonts {font_set[:12]}")
    return Check("inputs.unchanged", not moved, ERROR, "every input matches its plan hash",
                 "unchanged" if not moved else "changed or missing: " + ", ".join(moved))
