"""smart_pacing.py — Audio silence & dead-air tightening with margin padding.

FIRST-PARTY MODULE. Inspired by WyattBlue/auto-editor core timeline principles.
Optimizes short-form video pacing by trimming conversational pauses and dead air
while preserving natural speech cadence through millisecond lead-in/tail-out margins.
"""

import json
import os
import re
import subprocess
from typing import Dict, List, Optional, Tuple

from ffmpeg_utils import video_encode_args, QUALITY_FAST


def get_media_duration(file_path: str) -> float:
    """Return the container duration in seconds using ffprobe."""
    if not os.path.exists(file_path):
        return 0.0
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        file_path
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if res.returncode == 0 and res.stdout.strip():
            return max(0.0, float(res.stdout.strip()))
    except Exception as e:
        print(f"[smart_pacing] ffprobe error on {file_path}: {e}")
    return 0.0


def detect_silence_intervals(
    media_path: str,
    silence_threshold_db: float = -30.0,
    min_silence_duration: float = 0.30
) -> List[Tuple[float, float]]:
    """Detect silent intervals in an audio/video stream using FFmpeg silencedetect.

    Returns:
        List of (start_sec, end_sec) tuples representing silent segments.
    """
    if not os.path.exists(media_path):
        return []

    cmd = [
        "ffmpeg", "-hide_banner", "-nostats",
        "-i", media_path,
        "-af", f"silencedetect=noise={silence_threshold_db}dB:d={min_silence_duration}",
        "-f", "null", "-"
    ]

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        output = res.stderr or ""
    except Exception as e:
        print(f"[smart_pacing] silencedetect failed on {media_path}: {e}")
        return []

    start_pattern = re.compile(r"silence_start:\s*([0-9.]+)")
    end_pattern = re.compile(r"silence_end:\s*([0-9.]+)")

    intervals: List[Tuple[float, float]] = []
    current_start: Optional[float] = None

    for line in output.splitlines():
        start_match = start_pattern.search(line)
        if start_match:
            current_start = float(start_match.group(1))

        end_match = end_pattern.search(line)
        if end_match and current_start is not None:
            end_val = float(end_match.group(1))
            if end_val > current_start:
                intervals.append((current_start, end_val))
            current_start = None

    # If silence started and ran to the end of the media file
    if current_start is not None:
        total_dur = get_media_duration(media_path)
        if total_dur > current_start:
            intervals.append((current_start, total_dur))

    return intervals


def invert_silence_to_speech(
    silence_intervals: List[Tuple[float, float]],
    total_duration: float
) -> List[Tuple[float, float]]:
    """Invert silence intervals into active speech/sound segments.

    Given [(silence_start, silence_end), ...], returns [(speech_start, speech_end), ...].
    """
    if total_duration <= 0.0:
        return []

    if not silence_intervals:
        return [(0.0, total_duration)]

    # Clean and sort intervals
    sorted_silence = sorted(silence_intervals, key=lambda x: x[0])
    speech_segments: List[Tuple[float, float]] = []
    prev_end = 0.0

    for s_start, s_end in sorted_silence:
        # Clamp to bounds
        s_start = max(0.0, min(total_duration, s_start))
        s_end = max(0.0, min(total_duration, s_end))

        if s_start > prev_end:
            speech_segments.append((prev_end, s_start))
        prev_end = max(prev_end, s_end)

    if prev_end < total_duration:
        speech_segments.append((prev_end, total_duration))

    return speech_segments


def apply_margin_padding(
    speech_segments: List[Tuple[float, float]],
    lead_in: float = 0.15,
    tail_out: float = 0.20,
    total_duration: Optional[float] = None,
    min_keep_duration: float = 0.10
) -> List[Tuple[float, float]]:
    """Apply Auto-Editor style margin padding around speech segments.

    Adds lead_in seconds before and tail_out seconds after each segment so words,
    plosives, and trailing vowels are never clipped. Merges any overlapping or
    adjacent intervals.
    """
    if not speech_segments:
        return []

    expanded: List[Tuple[float, float]] = []
    max_d = total_duration if total_duration is not None else float("inf")

    for start, end in speech_segments:
        padded_start = max(0.0, start - lead_in)
        padded_end = min(max_d, end + tail_out)
        if padded_end > padded_start:
            expanded.append((padded_start, padded_end))

    if not expanded:
        return []

    # Merge overlapping or touching intervals
    expanded.sort(key=lambda x: x[0])
    merged: List[Tuple[float, float]] = [expanded[0]]

    for cur_start, cur_end in expanded[1:]:
        prev_start, prev_end = merged[-1]
        if cur_start <= prev_end:  # Overlap or touch
            merged[-1] = (prev_start, max(prev_end, cur_end))
        else:
            merged.append((cur_start, cur_end))

    # Filter out tiny noise blips
    final_segments = [
        (s, e) for (s, e) in merged if (e - s) >= min_keep_duration
    ]
    return final_segments or merged


def compute_pacing_edl(
    media_path: str,
    silence_threshold_db: float = -30.0,
    min_silence_duration: float = 0.35,
    lead_in: float = 0.12,
    tail_out: float = 0.18,
    preset: str = "balanced"
) -> Dict:
    """Compute active edit decision ranges for an audio/video file based on pacing presets.

    Presets:
        - "viral_fast": Tight 80ms/120ms margins, cuts pauses > 0.25s.
        - "balanced": Natural 120ms/180ms margins, cuts pauses > 0.35s.
        - "relaxed": Conversational 200ms/250ms margins, cuts pauses > 0.50s.
    """
    if preset == "viral_fast":
        silence_threshold_db = -28.0
        min_silence_duration = 0.25
        lead_in, tail_out = 0.08, 0.12
    elif preset == "relaxed":
        silence_threshold_db = -32.0
        min_silence_duration = 0.50
        lead_in, tail_out = 0.20, 0.25

    total_duration = get_media_duration(media_path)
    if total_duration <= 0.0:
        return {
            "total_duration": 0.0,
            "tightened_duration": 0.0,
            "savings_seconds": 0.0,
            "segments": [],
            "needs_tightening": False,
        }

    silence = detect_silence_intervals(media_path, silence_threshold_db, min_silence_duration)
    speech = invert_silence_to_speech(silence, total_duration)
    padded = apply_margin_padding(speech, lead_in=lead_in, tail_out=tail_out, total_duration=total_duration)

    tightened_duration = sum(end - start for start, end in padded)
    savings = max(0.0, total_duration - tightened_duration)

    return {
        "total_duration": total_duration,
        "tightened_duration": tightened_duration,
        "savings_seconds": savings,
        "segments": padded,
        "silence_count": len(silence),
        "needs_tightening": (savings >= 0.35 and len(padded) > 1),
    }


def tighten_audio_file(
    input_audio: str,
    output_audio: str,
    silence_threshold_db: float = -30.0,
    min_silence_duration: float = 0.35,
    lead_in: float = 0.10,
    tail_out: float = 0.15,
    min_savings: float = 0.25
) -> Dict:
    """Tighten an audio file by cutting out dead pauses while padding speech.

    Ideal for Voiceover / TTS files before scene-syncing.
    Returns metadata dict with before/after durations and savings.
    """
    plan = compute_pacing_edl(
        input_audio,
        silence_threshold_db=silence_threshold_db,
        min_silence_duration=min_silence_duration,
        lead_in=lead_in,
        tail_out=tail_out
    )

    if not plan["needs_tightening"] or plan["savings_seconds"] < min_savings:
        # Pacing is already tight, copy directly
        cmd = ["ffmpeg", "-y", "-i", input_audio, "-c", "copy", output_audio]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        plan["applied"] = False
        return plan

    segments = plan["segments"]
    # Build filtergraph using atrim + asetpts + concat
    filter_parts = []
    concat_inputs = []

    for idx, (start, end) in enumerate(segments):
        filter_parts.append(
            f"[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{idx}];"
        )
        concat_inputs.append(f"[a{idx}]")

    concat_str = "".join(concat_inputs) + f"concat=n={len(segments)}:v=0:a=1[aout]"
    filter_graph = "".join(filter_parts) + concat_str

    is_wav = output_audio.lower().endswith(".wav")
    codec_args = ["-c:a", "pcm_s16le"] if is_wav else ["-c:a", "aac", "-b:a", "192k"]

    cmd = [
        "ffmpeg", "-y",
        "-i", input_audio,
        "-filter_complex", filter_graph,
        "-map", "[aout]",
        *codec_args,
        output_audio
    ]

    res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if res.returncode != 0 or not os.path.exists(output_audio) or os.path.getsize(output_audio) == 0:
        print(f"[smart_pacing] Audio tighten encode failed: {res.stderr[-300:]}")
        # Fallback to copy
        subprocess.run(["ffmpeg", "-y", "-i", input_audio, "-c", "copy", output_audio],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        plan["applied"] = False
    else:
        plan["applied"] = True

    return plan


def tighten_video_clip(
    input_video: str,
    output_video: str,
    preset: str = "balanced",
    min_savings: float = 0.50
) -> Dict:
    """Tighten video and audio streams synchronously based on acoustic dead air.

    Returns plan metadata including cut decision ranges.
    """
    plan = compute_pacing_edl(input_video, preset=preset)

    if not plan["needs_tightening"] or plan["savings_seconds"] < min_savings:
        # Already tight; copy or link
        cmd = ["ffmpeg", "-y", "-i", input_video, "-c", "copy", output_video]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        plan["applied"] = False
        return plan

    segments = plan["segments"]
    filter_parts = []
    v_inputs = []
    a_inputs = []

    for idx, (start, end) in enumerate(segments):
        filter_parts.append(
            f"[0:v]trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS[v{idx}];"
            f"[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{idx}];"
        )
        v_inputs.append(f"[v{idx}]")
        a_inputs.append(f"[a{idx}]")

    concat_str = (
        "".join(v_inputs) + "".join(a_inputs) +
        f"concat=n={len(segments)}:v=1:a=1[vout][aout]"
    )
    filter_graph = "".join(filter_parts) + concat_str

    cmd = [
        "ffmpeg", "-y",
        "-i", input_video,
        "-filter_complex", filter_graph,
        "-map", "[vout]",
        "-map", "[aout]",
        *video_encode_args(QUALITY_FAST),
        "-c:a", "aac", "-b:a", "192k",
        output_video
    ]

    res = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    if res.returncode != 0 or not os.path.exists(output_video) or os.path.getsize(output_video) == 0:
        print(f"[smart_pacing] Video tighten encode failed: {res.stderr[-300:]}")
        subprocess.run(["ffmpeg", "-y", "-i", input_video, "-c", "copy", output_video],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        plan["applied"] = False
    else:
        plan["applied"] = True

    return plan
