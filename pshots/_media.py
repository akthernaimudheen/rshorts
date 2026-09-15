"""_media.py — reading facts out of media files. PRIVATE to pshots.

Every input is opened through the `file` protocol only, so a media file cannot
make ffmpeg fetch a URL or read a playlist of other files.
"""

import hashlib
import json
import math
import os

from ._tools import run

CHUNK = 1 << 20


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def snapshot(path: str) -> tuple:
    """(sha256, size, mtime_ns): what 'unchanged' means for one file."""
    before = os.stat(path)
    digest = sha256_file(path)
    return digest, before.st_size, before.st_mtime_ns


def url(path: str) -> str:
    return "file:" + os.path.abspath(path)


def _json(tools, args, path, control, stage):
    code, stdout, _stderr = run([tools[1], "-v", "error", "-protocol_whitelist", "file", *args,
                                 "-of", "json", url(path)], control=control, stage=stage)
    if code != 0:
        return None
    try:
        return json.loads(stdout.decode("utf-8"))
    except ValueError:
        return None


def probe(tools, path, control, stage="probe"):
    """Streams and format, or None when ffprobe cannot read the file."""
    return _json(tools, ["-show_streams", "-show_format"], path, control, stage)


def count_frames(tools, path, control, stage):
    """(decoded frame count, width, height, pix_fmt) of the first video stream."""
    data = _json(tools, ["-count_frames", "-select_streams", "v:0", "-show_entries",
                         "stream=nb_read_frames,width,height,pix_fmt"], path, control, stage)
    streams = (data or {}).get("streams") or []
    if not streams:
        return None
    stream = streams[0]
    try:
        return (int(stream.get("nb_read_frames")), int(stream.get("width")),
                int(stream.get("height")), stream.get("pix_fmt"))
    except (TypeError, ValueError):
        return None


def video_timestamps(tools, path, control, stage):
    """(time_base (num, den), presentation timestamps, end timestamp) of decoded frames."""
    data = _json(tools, ["-select_streams", "v:0", "-show_entries",
                         "stream=time_base:frame=pts,best_effort_timestamp,duration"],
                 path, control, stage)
    if not data or not data.get("streams"):
        return None
    try:
        num, den = (int(part) for part in data["streams"][0]["time_base"].split("/"))
    except (KeyError, ValueError):
        return None
    stamps, durations = [], []
    for frame in data.get("frames") or []:
        value = frame.get("pts", frame.get("best_effort_timestamp"))
        if value is None:
            return None
        stamps.append(int(value))
        durations.append(int(frame.get("duration") or 0))
    end = stamps[-1] + durations[-1] if stamps else None
    return (num, den), stamps, end


def decode_errors(tools, path, control, stage) -> tuple:
    """(returncode, stderr text) of a full decode of every stream."""
    code, _stdout, stderr = run([tools[0], "-nostdin", "-hide_banner", "-v", "error",
                                 "-protocol_whitelist", "file", "-i", url(path),
                                 "-map", "0", "-f", "null", "-"], control=control, stage=stage)
    return code, stderr.decode("utf-8", "replace").strip()


def decoded_audio_samples(tools, path, channels, control, stage):
    """Samples actually delivered by the first audio stream, after edit lists."""
    code, stdout, _stderr = run([tools[0], "-nostdin", "-hide_banner", "-v", "error",
                                 "-protocol_whitelist", "file", "-i", url(path),
                                 "-map", "0:a:0", "-f", "s16le", "-acodec", "pcm_s16le",
                                 "-ac", str(channels), "-"], control=control, stage=stage)
    if code != 0:
        return None
    return len(stdout) // (2 * channels)


def grey_frames(tools, path, indices, control, stage, size) -> dict:
    """Tiny grey thumbnails of the frames at `indices`, by index."""
    wanted = sorted(set(indices))
    if not wanted:
        return {}
    expression = "+".join(f"eq(n,{index})" for index in wanted)
    code, stdout, _stderr = run(
        [tools[0], "-nostdin", "-hide_banner", "-v", "error", "-protocol_whitelist", "file",
         "-i", url(path), "-map", "0:v:0",
         "-vf", f"select='{expression}',scale={size}:{size}:flags=area,format=gray",
         "-fps_mode", "passthrough", "-f", "rawvideo", "-"], control=control, stage=stage)
    if code != 0:
        return {}
    area = size * size
    frames = [stdout[offset:offset + area] for offset in range(0, len(stdout) - area + 1, area)]
    return dict(zip(wanted, frames))


def psnr(first: bytes, second: bytes) -> float:
    if len(first) != len(second) or not first:
        return 0.0
    error = sum((a - b) * (a - b) for a, b in zip(first, second)) / len(first)
    return math.inf if error == 0 else 10 * math.log10(255 * 255 / error)
