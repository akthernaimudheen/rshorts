"""audio_mix.py — narration first, then everything else.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

Three layers with a strict order of precedence:

    1. narration   always intelligible, on a phone speaker, in a noisy room
    2. music       carries the arc, never competes for the same space
    3. sfx         punctuation, under both

The old mix was a fixed music gain and a fixed duck. That is fine for a bed
that does nothing, and wrong for one that is supposed to open up at the
reveal: a constant duck either buries the peak or lets the bed cover the
sentence the whole video was built to deliver.

HOW THE MUSIC LEVEL IS DECIDED
------------------------------
Two things multiply. The story's own music curve says how big the bed should
be at this moment, and sidechain compression says how much room the narrator
needs RIGHT NOW. The curve is a slow, deliberate shape; the ducking is fast
and reactive. Together the bed grows through the video and still gets out of
the way of every syllable - which a single number cannot do.

Sidechain compression is used where the build has it, because it responds to
the actual speech envelope rather than to a guess about where words are. The
fallback is a static duck, which is worse and is never silently substituted.

LOUDNESS IS MEASURED, NOT ASSUMED
---------------------------------
The result is normalised to a broadcast-style target and then measured again.
A mix that clips is a mix that sounds cheap on exactly the device most people
will watch on, and "we set the gains carefully" is not evidence.
"""

from __future__ import annotations

import json
import os
import subprocess

# Integrated loudness target. -14 LUFS is the level short-form platforms
# normalise towards; mastering louder than the platform target just means the
# platform turns it down and the dynamics were spent for nothing.
TARGET_LUFS = -14.0
TARGET_PEAK_DB = -1.5


def _run(command: list, timeout: int = 600):
    return subprocess.run(command, check=True, capture_output=True,
                          text=True, timeout=timeout)


def measure(path: str) -> dict:
    """Integrated loudness and true peak of a finished mix.

    Reported so a render can be judged rather than trusted. `ebur128` writes
    its summary to stderr, which is why this parses text instead of asking
    for a value.
    """
    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", path,
             "-af", "ebur128=peak=true", "-f", "null", "-"],
            capture_output=True, text=True, timeout=300)
    except (subprocess.SubprocessError, OSError):
        return {}
    out = {}
    for line in (proc.stderr or "").splitlines():
        text = line.strip()
        for key, label in (("integratedLufs", "I:"), ("loudnessRange", "LRA:"),
                           ("truePeakDb", "Peak:")):
            if text.startswith(label):
                try:
                    out[key] = float(text.split()[1])
                except (IndexError, ValueError):
                    pass
    return out


def _curve_expression(points: list, floor: float = 0.0) -> str:
    """A music-gain expression over time, from the timeline's curve.

    Stepped at beat boundaries rather than smoothly interpolated: the beats
    ARE the shape, and smoothing between them would move the moment the bed
    opens away from the sentence that opens it.
    """
    if not points:
        return "1"
    pieces = []
    for index in range(0, len(points) - 1, 2):
        start = points[index][0]
        end = points[index + 1][0]
        value = max(floor, min(1.0, points[index][1]))
        pieces.append(f"between(t,{start:.3f},{end:.3f})*{value:.3f}")
    return "+".join(pieces) or "1"


def _has_sidechain() -> bool:
    try:
        proc = subprocess.run(["ffmpeg", "-hide_banner", "-filters"],
                              capture_output=True, text=True, timeout=60)
    except (subprocess.SubprocessError, OSError):
        return False
    return "sidechaincompress" in (proc.stdout or "")


def build(voice_path: str, out_path: str, *, music: dict | None = None,
          sfx_events: list | None = None, music_curve: list | None = None,
          bed_db: float = -22.0, duck_db: float = -8.0,
          total: float = 0.0, log=None) -> dict:
    """Mix narration, bed and effects into one track. Never raises.

    Returns what was actually done, including the measured loudness, so the
    export can record it and an operator can see whether the mix is real.
    Any failure falls back to the narration alone, because a video with plain
    narration is a video and a failed mux is not.
    """
    say = log or (lambda message: None)
    report = {"music": False, "sfx": 0, "ducking": "none",
              "synthetic_music": bool(music and music.get("synthetic"))}

    inputs = ["-i", voice_path]
    filters = []
    mix_labels = ["[voice]"]
    # Narration is the reference everything else is placed against, so it is
    # levelled first and then left alone.
    #
    # The window is long ON PURPOSE. `g` is how many frames the normaliser
    # smooths its gain over, and at the previous g=5 with f=200ms it adapted
    # inside a single second - fast enough to level one SENTENCE against the
    # next. That is exactly the dynamic range a delivery is made of, and it
    # silently erased the story's intensity curve: measured on real narration,
    # the curve added 2.0 LU to the stem and this filter gave back 0.4 of it.
    #
    # At g=101 it adapts over roughly twenty seconds, which still corrects the
    # slow level drift this exists to correct - a synthesiser wandering across
    # a minute of speech, a beat that came back hot - while leaving the
    # relationship between one line and the next alone. Measured on the same
    # material, the full 2.0 LU survives.
    filters.append("[0:a]aformat=sample_fmts=fltp:sample_rates=48000:"
                   "channel_layouts=stereo,dynaudnorm=f=500:g=101:p=0.9[voice]")

    index = 1
    if music and music.get("path") and os.path.isfile(music["path"]):
        inputs += ["-stream_loop", "-1", "-i", music["path"]]
        curve = _curve_expression(music_curve or [], floor=0.10)
        bed_gain = 10 ** (bed_db / 20.0)
        # The bed is trimmed to length, shaped by the story's own curve, then
        # placed under the narration.
        chain = (f"[{index}:a]aformat=sample_fmts=fltp:sample_rates=48000:"
                 f"channel_layouts=stereo,"
                 f"atrim=0:{max(1.0, total):.3f},asetpts=N/SR/TB,"
                 f"volume='{bed_gain:.5f}*({curve})':eval=frame,"
                 f"afade=t=in:st=0:d=1.2,"
                 f"afade=t=out:st={max(0.0, total - 2.0):.3f}:d=2.0[bed]")
        filters.append(chain)
        if _has_sidechain():
            # Reactive: the bed moves out of the way of the actual speech
            # envelope instead of a guess about where the words are.
            filters.append(
                "[voice]asplit=2[voice_out][key];"
                f"[bed][key]sidechaincompress=threshold=0.05:ratio=6:"
                f"attack=8:release=320:makeup=1[bed_ducked]")
            mix_labels = ["[voice_out]", "[bed_ducked]"]
            report["ducking"] = "sidechain"
        else:
            static = 10 ** (duck_db / 20.0)
            filters.append(f"[bed]volume={static:.5f}[bed_ducked]")
            mix_labels.append("[bed_ducked]")
            report["ducking"] = "static"
            say("   sidechaincompress unavailable; using a static duck")
        report["music"] = True
        index += 1

    for event in (sfx_events or []):
        path = event.get("path")
        if not path or not os.path.isfile(path):
            continue
        inputs += ["-i", path]
        label = f"[sfx{index}]"
        # Delayed into place. adelay wants milliseconds per channel.
        offset = int(max(0.0, float(event.get("at") or 0.0)) * 1000)
        filters.append(
            f"[{index}:a]aformat=sample_fmts=fltp:sample_rates=48000:"
            f"channel_layouts=stereo,adelay={offset}|{offset}{label}")
        mix_labels.append(label)
        report["sfx"] += 1
        index += 1

    if len(mix_labels) == 1 and not report["music"]:
        # Nothing to mix. Still normalised, so a video with no bed does not
        # arrive at a different loudness from one with.
        filters.append("[voice]anull[premix]")
    else:
        filters.append("".join(mix_labels) +
                       f"amix=inputs={len(mix_labels)}:normalize=0:"
                       f"dropout_transition=0[premix]")

    # Normalise, then limit, then trim. loudnorm before the limiter so the
    # limiter catches transients rather than doing the levelling.
    #
    # The final `volume` is not redundant. Single-pass loudnorm only estimates
    # its gain, and a measured mix came back at exactly 0.0 dBTP - sitting on
    # the clipping ceiling, which is where a lossy encoder turns transients
    # into distortion on the phone speakers most of this is watched on. A
    # fixed pull-down after limiting guarantees the headroom the target asks
    # for instead of hoping the estimate was right.
    headroom = 10 ** (TARGET_PEAK_DB / 20.0)
    filters.append(f"[premix]loudnorm=I={TARGET_LUFS}:TP={TARGET_PEAK_DB}:"
                   f"LRA=11,"
                   f"alimiter=limit={headroom:.4f},"
                   f"volume={headroom:.4f}[out]")

    command = (["ffmpeg", "-y", "-loglevel", "error"] + inputs +
               ["-filter_complex", ";".join(filters), "-map", "[out]",
                "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le"])
    if total > 0:
        command += ["-t", f"{total:.3f}"]
    command += [out_path]

    try:
        _run(command)
    except (subprocess.SubprocessError, OSError) as exc:
        detail = getattr(exc, "stderr", "") or ""
        say(f"   audio mix failed ({type(exc).__name__}); "
            f"using narration alone: {str(detail)[:160]}")
        try:
            _run(["ffmpeg", "-y", "-loglevel", "error", "-i", voice_path,
                  "-af", f"loudnorm=I={TARGET_LUFS}:TP={TARGET_PEAK_DB}:LRA=11",
                  "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", out_path])
        except (subprocess.SubprocessError, OSError):
            return {**report, "ok": False, "path": voice_path}
        return {**report, "music": False, "sfx": 0, "ducking": "none",
                "ok": False, "path": out_path}

    loudness = measure(out_path)
    say(f"   🔊 mix: music={report['music']} duck={report['ducking']} "
        f"sfx={report['sfx']} "
        f"I={loudness.get('integratedLufs', '?')}LUFS "
        f"peak={loudness.get('truePeakDb', '?')}dB")
    return {**report, "ok": True, "path": out_path, "loudness": loudness}


def clipping(loudness: dict) -> bool:
    """Whether the measured mix is over the peak ceiling."""
    peak = loudness.get("truePeakDb")
    return peak is not None and peak > 0.0


def report_json(report: dict) -> str:
    return json.dumps({k: v for k, v in (report or {}).items() if k != "path"},
                      separators=(",", ":"), default=str)
