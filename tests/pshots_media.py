"""Synthetic media and EditPlans for the Pshots engine tests.

Not a test module (no test_ prefix). Sources are generated at test time with
ffmpeg's lavfi sources - no binary media is committed. Plans are built from the
public `pshots` API only, so an engine test can never pass by leaning on a
private module.
"""

import hashlib
import os
import shutil
import subprocess

import pshots

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"
ASSET_ID = "4b1e2c3d-0000-4000-8000-00000000a001"
JOB_ID = "0b1f0000-0000-4000-8000-00000000b002"
ACTOR = "system:pshots_tests"
AT = "2026-09-15T12:00:00Z"

COLOURS = {"red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255),
           "yellow": (255, 255, 0), "white": (255, 255, 255)}


def ffmpeg(*args):
    subprocess.run([FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args],
                   check=True, capture_output=True, timeout=300)


def sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def fake_hash(label) -> str:
    return hashlib.sha256(f"pshots-tests:{label}".encode()).hexdigest()


def snapshot(path):
    stat = os.stat(path)
    return sha256(path), stat.st_size, stat.st_mtime_ns


# --------------------------------------------------------------------------- #
# sources
# --------------------------------------------------------------------------- #

def colour_clip(path, colour, *, rate="30", seconds=2, size="320x240"):
    ffmpeg("-f", "lavfi", "-i", f"color=c={colour}:s={size}:r={rate}:d={seconds}",
           "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path)
    return path


def pattern_clip(path, *, rate="25", seconds=3, size="320x240"):
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d={seconds}",
           "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path)
    return path


def still(path, colour="white", size="320x240"):
    ffmpeg("-f", "lavfi", "-i", f"color=c={colour}:s={size}", "-frames:v", "1", path)
    return path


def mix(path, samples, *, channels=1, frequency=440):
    layout = "mono" if channels == 1 else "stereo"
    ffmpeg("-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=48000",
           "-af", f"aformat=channel_layouts={layout},atrim=end_sample={samples}",
           "-c:a", "pcm_s16le", path)
    return path


def captions(path, *, lines=("FIRST LINE", "SECOND LINE"), step=0.5):
    events = "".join(
        f"Dialogue: 0,0:00:{index * step:05.2f},0:00:{(index + 1) * step:05.2f},Default,,0,0,0,,{text}\n"
        for index, text in enumerate(lines))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(
            "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n"
            "ScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
            "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
            "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            "Style: Default,Anton,120,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,0,0,0,0,"
            "100,100,0,0,1,6,0,2,40,40,300,1\n\n[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            + events)
    return path


def font_set(directory):
    os.makedirs(directory, exist_ok=True)
    shutil.copyfile(os.path.join(ROOT, "fonts", "Anton-Regular.ttf"),
                    os.path.join(directory, "Anton-Regular.ttf"))
    return directory


# --------------------------------------------------------------------------- #
# plans
# --------------------------------------------------------------------------- #

def plan(shots, *, rate=(30, 1), width=180, height=320, mix_sha, channels=1,
         caption=None, extra_samples=0):
    """A valid EditPlan from shot specs, built with the public pshots API.

    Each shot spec is a dict: beat, shot, samples (length at 48 kHz), source
    sha, and optionally kind, in_us, fill, direction, zoom. `extra_samples`
    is not used by the plan; it documents that mixes may be shorter.
    """
    fps = pshots.FrameRate(*rate)
    boundaries = [0]
    for spec in shots:
        boundaries.append(boundaries[-1] + spec["samples"])
    cuts = pshots.cut_frames(boundaries, fps)
    canvas = {"width": width, "height": height, "sar": {"num": 1, "den": 1},
              "pix_fmt": "yuv420p", "fps": fps.as_mapping()}
    entries, scenes = [], {}
    for index, spec in enumerate(shots):
        identity = pshots.scene_id(spec["beat"], spec["shot"])
        kind = spec.get("kind", "video")
        entry = {
            "scene_id": identity, "beat": spec["beat"], "shot": spec["shot"],
            "samples": [boundaries[index], boundaries[index + 1]],
            "frames": [cuts[index], cuts[index + 1]],
            "picture": {
                "source": {"sha256": spec["sha"], "kind": kind,
                           "in_us": 0 if kind == "image" else spec.get("in_us", 0),
                           "fill": "hold" if kind == "image" else spec.get("fill", "loop")},
                "motion": {"kind": "ken_burns",
                           "direction": spec.get("direction", "push_in" if index % 2 == 0 else "pull_out"),
                           "zoom_per_frame_ppm": spec.get("zoom", 800),
                           "zoom_limit_ppm": 1_150_000},
                "conform_version": 1,
            },
        }
        entry["picture"]["conform_key"] = pshots.conform_key(entry, canvas)
        entries.append(entry)
        scenes[identity] = {"provenance_sha256": fake_hash(f"credit:{identity}:{spec['sha']}"),
                            "introduced_in": 1, "decision": "pipeline",
                            "verification_state": "verified"}
    frame_count = cuts[-1]
    if caption:
        caption_media = {"kind": "ass_burn", "ass_sha256": caption[0], "font_set_sha256": caption[1]}
        caption_product = {"timings_sha256": fake_hash("timings"), "source": "whisper", "introduced_in": 1}
    else:
        caption_media = {"kind": "none"}
        caption_product = {"timings_sha256": None, "source": "none", "introduced_in": 1}
    document = {
        "schema": "ptshort.editplan", "schema_version": 1,
        "export": {"asset_id": ASSET_ID, "job_id": JOB_ID},
        "version": 1, "parent_version": None, "rollback_of": None,
        "created": {"actor": ACTOR, "at": AT, "reason": "initial"},
        "media": {
            "canvas": canvas,
            "clock": {"sample_rate": 48_000, "total_samples": boundaries[-1],
                      "frame_count": frame_count, "range": "half_open",
                      "rounding": "cumulative_half_up_v1"},
            "shots": entries,
            "overlay": {"kind": "none"},
            "audio": {"mix_sha256": mix_sha,
                      "samples": pshots.audio_samples_for_frames(frame_count, fps),
                      "sample_rate": 48_000, "channels": channels},
            "captions": caption_media,
            "profile": {"name": "ptshort_vertical_h264", "version": 1},
        },
        "product": {"script_sha256": fake_hash("script"), "scenes": scenes,
                    "audio": {"provenance_sha256": fake_hash("music"), "introduced_in": 1},
                    "captions": caption_product},
    }
    check = pshots.validate_plan(document)
    assert check.ok, check.problems
    return document


def replace_scene(document, identity, new_sha, *, version=2):
    """The next version with one scene's source replaced, via public primitives only."""
    import copy
    new = copy.deepcopy(document)
    for shot in new["media"]["shots"]:
        if shot["scene_id"] == identity:
            shot["picture"]["source"]["sha256"] = new_sha
            shot["picture"]["conform_key"] = pshots.conform_key(shot, new["media"]["canvas"])
    new["product"]["scenes"][identity] = {"provenance_sha256": fake_hash(f"credit:{identity}:{new_sha}"),
                                          "introduced_in": version, "decision": "replaced",
                                          "verification_state": "verified"}
    new.update(version=version, parent_version=version - 1, rollback_of=None)
    new["created"] = {"actor": ACTOR, "at": AT, "reason": "scene_fix"}
    assert pshots.validate_plan(new).ok
    return new


# --------------------------------------------------------------------------- #
# reading results
# --------------------------------------------------------------------------- #

def frame_colours(path, size=8):
    """Mean RGB of every decoded frame."""
    result = subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-i", path, "-map", "0:v:0",
                             "-vf", f"scale={size}:{size}:flags=area,format=rgb24",
                             "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                            check=True, capture_output=True, timeout=300).stdout
    area = size * size * 3
    colours = []
    for offset in range(0, len(result), area):
        block = result[offset:offset + area]
        colours.append(tuple(sum(block[channel::3]) // (size * size) for channel in range(3)))
    return colours


def nearest(colour, palette):
    return min(palette, key=lambda name: sum((a - b) ** 2 for a, b in zip(colour, COLOURS[name])))


def ffprobe_pts(path) -> list:
    """Presentation timestamps of every decoded video frame, in order."""
    import json
    result = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                             "frame=pts", "-of", "json", path], check=True, capture_output=True,
                            timeout=300)
    return [int(frame["pts"]) for frame in json.loads(result.stdout)["frames"]]


def decoded_digest(path) -> str:
    """md5 over every decoded video frame and audio sample: media identity,
    independent of container bytes."""
    result = subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-i", path, "-map", "0",
                             "-f", "md5", "-"], check=True, capture_output=True, timeout=300)
    return result.stdout.decode().strip()


def rewrite(source, target, video_filter, *, timescale=15360):
    """A defective copy of a render: its video re-encoded through `video_filter`."""
    ffmpeg("-i", source, "-map", "0", "-vf", video_filter, "-c:v", "libx264", "-preset",
           "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "copy", "-fps_mode", "passthrough",
           "-enc_time_base:v", f"1/{timescale}", "-video_track_timescale", str(timescale),
           "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:v", "+bitexact",
           "-metadata:s:v", "encoder=", target)
    return target


def fault_toolchain(directory, *, stage_prefix, mode):
    """A Toolchain whose ffmpeg misbehaves in one named stage, via the public
    `Toolchain` hook and the documented `PSHOTS_STAGE` environment variable.

    mode "fail": exit 1 in that stage. mode "drop_frame": run the real step,
    then re-encode its output without frame 5.
    """
    import sys
    script = os.path.join(directory, "faulty-ffmpeg")
    with open(script, "w", encoding="utf-8") as handle:
        handle.write(
            f"#!{sys.executable}\n"
            "import os, subprocess, sys\n"
            f"REAL = {FFMPEG!r}\n"
            "stage = os.environ.get('PSHOTS_STAGE', '')\n"
            f"hit = stage.startswith({stage_prefix!r})\n"
            f"if hit and {mode!r} == 'fail':\n"
            "    sys.stderr.write('injected failure\\n'); sys.exit(1)\n"
            "code = subprocess.call([REAL] + sys.argv[1:])\n"
            f"if hit and code == 0 and {mode!r} == 'drop_frame':\n"
            "    out = sys.argv[-1]\n"
            "    tmp = out + '.fault.mp4'\n"
            "    subprocess.check_call([REAL, '-nostdin', '-v', 'error', '-y', '-i', out, '-map', '0',\n"
            "        '-vf', \"select='not(eq(n,5))',settb=1/15360,setpts=N*512\", '-c:v', 'libx264',\n"
            "        '-pix_fmt', 'yuv420p', '-c:a', 'copy', '-fps_mode', 'passthrough',\n"
            "        '-video_track_timescale', '15360', '-map_metadata', '-1', '-fflags', '+bitexact',\n"
            "        '-flags:v', '+bitexact', '-metadata:s:v', 'encoder=', '-f', 'mp4', tmp])\n"
            "    os.replace(tmp, out)\n"
            "sys.exit(code)\n")
    os.chmod(script, 0o755)
    return pshots.Toolchain(ffmpeg=script, ffprobe=FFPROBE)
