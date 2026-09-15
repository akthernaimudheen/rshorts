"""Stock footage plays at real speed whatever its frame rate.

FIRST-PARTY TEST.

The segment builder fed source frames straight into zoompan, which emits one
output frame per input frame at 30 fps. A 24 fps clip therefore ran 1.25x
fast and a 60 fps clip at half speed. Each source here is red for its first
two seconds and blue after, so the colour at a given output time says how
much source time was consumed.
"""

import subprocess

import pytest

import faceless_local


def _colour_at(path, seconds):
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{seconds:.3f}", "-i", path,
                          "-frames:v", "1", "-vf", "scale=1:1,format=rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, check=True, timeout=60).stdout
    red, _green, blue = raw[:3]
    return "red" if red > blue else "blue"


@pytest.mark.parametrize("rate, probe_at, expected", [
    ("60", 2.5, "blue"),    # half-speed playback would still be red here
    ("24", 1.8, "red"),     # 1.25x playback would already be blue here
    ("30", 1.8, "red"),
])
def test_a_segment_plays_its_source_at_real_speed(tmp_path, monkeypatch, rate, probe_at, expected):
    monkeypatch.setenv("FFMPEG_ENCODER", "x264")
    source = str(tmp_path / f"src_{rate}.mp4")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-f", "lavfi", "-i", f"color=c=red:s=320x568:r={rate}:d=2",
                    "-f", "lavfi", "-i", f"color=c=blue:s=320x568:r={rate}:d=3",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", source],
                   check=True, timeout=60)
    out = str(tmp_path / f"seg_{rate}.mp4")
    faceless_local._segment(source, 3.0, out, push_in=True)
    assert _colour_at(out, probe_at) == expected
