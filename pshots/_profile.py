"""_profile.py — render profile `ptshort_vertical_h264` v1. PRIVATE to pshots.

Everything that decides the bytes lives here, pinned, so a plan naming this
profile means one exact set of encoder decisions.

Determinism choices, each deliberate:
* libx264 with a FIXED thread count. x264's output depends on its thread
  count, so leaving it to the host's core count would give different bytes on
  different machines for the same plan.
* single-threaded filtergraphs.
* `+bitexact` everywhere, and all metadata stripped, so no creation time or
  library version string lands in the container.
"""

from fractions import Fraction

ENGINE_VERSION = "0.1.0"

PROFILE_NAME = "ptshort_vertical_h264"
PROFILE_VERSION = 1

X264_THREADS = "4"
CONFORM_VIDEO = ["-c:v", "libx264", "-preset", "fast", "-crf", "18",
                 "-threads", X264_THREADS, "-pix_fmt", "yuv420p"]
COMPOSE_VIDEO = ["-c:v", "libx264", "-preset", "medium", "-crf", "18",
                 "-threads", X264_THREADS, "-pix_fmt", "yuv420p"]
AUDIO_CODEC = ["-c:a", "aac", "-b:a", "128k"]
# The delivered loudness the legacy renderer applies at mux (ffmpeg_utils.LOUDNORM_FILTER).
LOUDNORM = "loudnorm=I=-14:TP=-2.0:LRA=11"
# `+bitexact` still leaves a per-stream "encoder: Lavc libx264" tag; it is
# cleared explicitly so the container carries nothing about the toolchain.
BITEXACT = ["-map_metadata", "-1", "-map_chapters", "-1", "-fflags", "+bitexact",
            "-flags:v", "+bitexact", "-flags:a", "+bitexact",
            "-metadata:s:v", "encoder=", "-metadata:s:a", "encoder="]
GLOBAL = ["-nostdin", "-hide_banner", "-loglevel", "error", "-y",
          "-filter_threads", "1", "-filter_complex_threads", "1"]

# The picture is scaled past the canvas before the Ken Burns move, as the
# legacy renderer does, so zooming never reveals an edge.
OVERSCAN = Fraction(5, 4)

AAC_FRAME_SAMPLES = 1024

# Shot-range verification: tiny grey thumbnails compared by PSNR.
THUMBNAIL = 32
RANGE_FLOOR_DB = 18.0          # a frame this unlike its own segment is the wrong picture
RANGE_MARGIN_DB = 3.0          # the right segment must win by this much at a cut
RANGE_AMBIGUOUS_DB = 35.0      # neighbours this alike cannot place a cut; not judged

# Forbidden container tags: anything that would differ between identical renders.
FORBIDDEN_TAGS = frozenset({"creation_time", "encoder", "location", "date"})


def timescale(rate) -> int:
    """An MP4 track timescale that holds one frame as a whole number of ticks
    (15360 at 30/1, 30000 at 30000/1001)."""
    if rate.den == 1:
        return rate.num * max(1, 15360 // rate.num)
    return rate.num


def ticks_per_frame(rate) -> int:
    ticks = Fraction(timescale(rate) * rate.den, rate.num)
    assert ticks.denominator == 1
    return ticks.numerator


def decimal_ppm(ppm: int) -> str:
    """Parts per million as an exact decimal string: 800 -> "0.0008"."""
    whole, fraction = divmod(ppm, 1_000_000)
    return f"{whole}.{fraction:06d}".rstrip("0").rstrip(".") or "0"


def seconds_from_us(microseconds: int) -> str:
    return f"{microseconds // 1_000_000}.{microseconds % 1_000_000:06d}"
