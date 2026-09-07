"""One real assembly, with real ffmpeg, no network.

FIRST-PARTY TEST. Slow by design and deliberately kept small.

Every other faceless test stubs subprocess, so ffmpeg never runs. That gap let
a refactor ship which crashed every render at caption timing - `durations` was
left behind as a local of the caller - while the full suite passed. A suite
that cannot run the thing it is testing will keep doing that.

This builds fixture footage and audio with ffmpeg itself, so it needs no
committed binaries and no provider, then asserts on the DECODED output rather
than on the commands that produced it.
"""

import os
import shutil
import subprocess

import pytest

import faceless_local


pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="needs ffmpeg and ffprobe on PATH")


def _run(args):
    return subprocess.run(args, capture_output=True, text=True, timeout=180)


def _probe(path, entries, stream="v:0"):
    out = _run(["ffprobe", "-v", "error", "-select_streams", stream,
                "-show_entries", entries, "-of", "csv=p=0", path])
    return out.stdout.strip()


def _make_clip(path, seconds, colour, marker_from):
    """A clip whose picture changes partway through.

    The second half is visibly brighter, so a nonzero source offset can be
    detected in the OUTPUT rather than inferred from the ffmpeg arguments.
    """
    _run(["ffmpeg", "-y", "-loglevel", "error",
          "-f", "lavfi", "-i",
          f"color=c={colour}:s=540x960:d={seconds}:r=30",
          "-f", "lavfi", "-i",
          f"color=c=white:s=540x960:d={seconds}:r=30",
          "-filter_complex",
          f"[0:v][1:v]overlay=enable='gte(t,{marker_from})'[v]",
          "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast",
          "-pix_fmt", "yuv420p", path])


def _make_voice(path, seconds):
    """Audible narration: a tone, not silence, so 'has audio' is testable."""
    _run(["ffmpeg", "-y", "-loglevel", "error",
          "-f", "lavfi", "-i", f"sine=frequency=330:duration={seconds}",
          "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", path])


class _Beat:
    def __init__(self, narration):
        self.narration = narration
        self.visual_query = "fixture"
        self.visual_alternatives = []
        self.must_show_subject = ""
        self.must_show_action = ""

    def visual_queries(self):
        return [self.visual_query]


class _Script:
    title = "Integration Fixture"
    hook = "does it decode"

    def __init__(self, beats):
        self.beats = beats


LAST_SENTENCE = "This final sentence must survive to the end."


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    """Assemble one real video from fixtures. Built once; asserted many ways."""
    work = tmp_path_factory.mktemp("assemble")
    durations = [3.0, 4.0]
    beats = [_Beat("The opening line introduces the idea."),
             _Beat(LAST_SENTENCE)]

    # Long enough that a 1.5s offset still leaves the beat covered, so the
    # clip cannot wrap and the offset is a real seek rather than a loop.
    clips = []
    for i, colour in enumerate(("red", "blue")):
        clip = str(work / f"src_{i}.mp4")
        _make_clip(clip, seconds=12.0, colour=colour, marker_from=6.0)
        clips.append(clip)

    voice = str(work / "vo.wav")
    _make_voice(voice, sum(durations))

    shots = [
        {"path": clips[0], "seconds": durations[0], "start": 0.0,
         "provenance": {"beat": 1}},
        # A nonzero offset into the brighter half of the second clip.
        {"path": clips[1], "seconds": durations[1], "start": 7.0,
         "provenance": {"beat": 2}},
    ]

    out = faceless_local.assemble(
        _Script(beats), [s["path"] for s in shots], durations, voice,
        str(work), log=lambda *a: None, music=False, shot_list=shots)
    return {"path": out, "dir": str(work), "durations": durations,
            "shots": shots}


# --------------------------------------------------------------------------- #

def test_a_file_is_produced(rendered):
    assert os.path.isfile(rendered["path"])
    assert os.path.getsize(rendered["path"]) > 10_000


def test_the_output_decodes(rendered):
    """Not just 'a file exists'. ffmpeg writes a file on some failures too."""
    result = _run(["ffmpeg", "-v", "error", "-i", rendered["path"],
                   "-f", "null", "-"])
    assert result.returncode == 0, result.stderr[-400:]
    assert "error" not in result.stderr.lower(), result.stderr[-400:]


def test_the_duration_matches_the_narration(rendered):
    """The picture must not run out before the last sentence finishes."""
    seconds = float(_probe(rendered["path"], "format=duration", stream="v:0")
                    or _run(["ffprobe", "-v", "error", "-show_entries",
                             "format=duration", "-of", "csv=p=0",
                             rendered["path"]]).stdout.strip())
    assert seconds == pytest.approx(sum(rendered["durations"]), abs=0.4)


def test_the_narration_is_present_and_audible(rendered):
    """A silent track would pass a duration check and fail every viewer."""
    codec = _probe(rendered["path"], "stream=codec_type", stream="a:0")
    assert "audio" in codec

    # Decoded to raw samples and measured directly. Parsing volumedetect from
    # the log needs info-level output, which is fragile across ffmpeg builds.
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", rendered["path"],
         "-map", "a:0", "-f", "s16le", "-acodec", "pcm_s16le", "-"],
        capture_output=True, timeout=180).stdout
    assert raw, "the audio stream decoded to nothing"
    import array
    samples = array.array("h")
    samples.frombytes(raw[:len(raw) // 2 * 2])
    peak = max(abs(v) for v in samples)
    assert peak > 1000, f"narration is effectively silent (peak {peak}/32767)"


def test_the_last_sentence_is_still_covered_by_picture(rendered):
    """Its beat is the final 4 seconds; if the video were short the sentence
    would play over nothing or be cut off."""
    total = float(_run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration", "-of", "csv=p=0",
                        rendered["path"]]).stdout.strip())
    assert total >= rendered["durations"][-1]


def test_a_nonzero_offset_actually_seeks(rendered):
    """Asserted on the PIXELS, not on the ffmpeg arguments.

    The second fixture clip turns white after six seconds and the shot seeks
    to seven, so the second half of the output must be bright. Reading the
    command line would only prove the flag was passed.
    """
    frame = os.path.join(rendered["dir"], "probe.png")
    at = rendered["durations"][0] + 1.0
    _run(["ffmpeg", "-y", "-v", "error", "-ss", str(at), "-i",
          rendered["path"], "-frames:v", "1", frame])
    assert os.path.isfile(frame)

    # Scaled to a single grey pixel and read as one byte. Deterministic, and
    # it does not depend on log formatting.
    pixel = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", frame, "-vf", "scale=1:1",
         "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, timeout=120).stdout
    assert pixel, "could not measure brightness"
    value = float(pixel[0])
    assert value > 150, (
        f"frame at {at}s has brightness {value}; the offset did not seek into "
        "the bright half of the source")


def test_one_segment_per_shot(rendered):
    """Several shots inside one beat must each become their own segment."""
    segments = [n for n in os.listdir(rendered["dir"])
                if n.startswith("seg_") and n.endswith(".mp4")]
    assert len(segments) == len(rendered["shots"])
