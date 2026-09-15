"""timebase.py — frames, samples, and the exact arithmetic between them.

FIRST-PARTY MODULE (Pshots P0). docs/pshots/EDITPLAN_V1.md §2 is the contract.

WHY THIS EXISTS
---------------
The faceless renderer gives each shot `round(seconds * 30)` frames on its own.
Every rounding error is up to half a frame and nothing corrects it, and shots
cut from one beat share the same fraction, so the errors point the same way
and add up: +53.3 ms over four measured shots, until `-shortest` trims
whichever stream ran long (2026-09-15).

Here nothing is rounded twice. Cuts come from CUMULATIVE sample positions of
the narration, so every interior cut lands within half a frame of its sentence
however many shots came before it. The end rounds UP, so audio is only ever
padded with silence: a beat's closing pause can legitimately be zero, and a
trim could cut a word.

All arithmetic is exact (`fractions.Fraction`). Nothing here accepts a float.
"""

import math
from bisect import bisect_right
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from fractions import Fraction

SAMPLE_RATE = 48000
ALLOWED_SAMPLE_RATES = frozenset({SAMPLE_RATE})
ALLOWED_FRAME_RATES = frozenset({
    (24, 1), (25, 1), (30, 1), (30000, 1001), (50, 1), (60, 1), (60000, 1001),
})


class TimebaseError(ValueError):
    """An argument the timeline contract cannot represent."""


def _integer(value, name: str, minimum: int = 0) -> int:
    if type(value) is not int:
        raise TimebaseError(f"{name} must be an integer, not {type(value).__name__}")
    if value < minimum:
        raise TimebaseError(f"{name} must be at least {minimum}, got {value}")
    return value


def _sample_rate(sample_rate) -> int:
    _integer(sample_rate, "sample rate", 1)
    if sample_rate not in ALLOWED_SAMPLE_RATES:
        raise TimebaseError(f"sample rate {sample_rate} is not allowed")
    return sample_rate


@dataclass(frozen=True)
class FrameRate:
    """A rational frame rate from the allowed set. 29.97 is 30000/1001, never a float."""

    num: int
    den: int

    def __post_init__(self):
        _integer(self.num, "frame rate numerator", 1)
        _integer(self.den, "frame rate denominator", 1)
        if (self.num, self.den) not in ALLOWED_FRAME_RATES:
            raise TimebaseError(f"{self.num}/{self.den} is not an allowed frame rate")

    @classmethod
    def from_mapping(cls, value) -> "FrameRate":
        if not isinstance(value, dict) or set(value) != {"num", "den"}:
            raise TimebaseError("a frame rate is an object with exactly num and den")
        return cls(value["num"], value["den"])

    def as_mapping(self) -> dict:
        return {"num": self.num, "den": self.den}

    @property
    def frame_seconds(self) -> Fraction:
        return Fraction(self.den, self.num)

    def __str__(self) -> str:
        return f"{self.num}/{self.den}"


def _exact(value) -> Fraction:
    if isinstance(value, (bool, float)) or not isinstance(value, (int, Fraction)):
        raise TimebaseError(f"expected an integer or Fraction, not {type(value).__name__}")
    return Fraction(value)


def round_half_up(value) -> int:
    """Nearest integer; exact halves go up. 99.5 -> 100, -0.5 -> 0."""
    return math.floor(_exact(value) + Fraction(1, 2))


def ceil_exact(value) -> int:
    return -math.floor(-_exact(value))


def frame_position(samples: int, rate: FrameRate, sample_rate: int = SAMPLE_RATE) -> Fraction:
    """Where a sample position falls on the frame axis, exactly."""
    _integer(samples, "sample position")
    return Fraction(samples * rate.num, _sample_rate(sample_rate) * rate.den)


def interior_cut(samples: int, rate: FrameRate, sample_rate: int = SAMPLE_RATE) -> int:
    """The frame an interior cut lands on: round half up of its cumulative
    sample position. Always within half a frame of the narration."""
    return round_half_up(frame_position(samples, rate, sample_rate))


def end_frame(total_samples: int, rate: FrameRate, sample_rate: int = SAMPLE_RATE) -> int:
    """Frame count for a narration of `total_samples`. Rounds UP, so the
    picture is never shorter than the words."""
    _integer(total_samples, "total samples", 1)
    return ceil_exact(frame_position(total_samples, rate, sample_rate))


def audio_samples_for_frames(frames: int, rate: FrameRate, sample_rate: int = SAMPLE_RATE) -> int:
    """Exact mix length for `frames` of picture (1600 per frame at 30/1, 48 kHz).
    Never less than the narration that produced `frames` via `end_frame`."""
    _integer(frames, "frame count", 1)
    return round_half_up(Fraction(frames * _sample_rate(sample_rate) * rate.den, rate.num))


def ms_to_samples(milliseconds: int, sample_rate: int = SAMPLE_RATE) -> int:
    """Milliseconds to samples. Exact for every allowed sample rate."""
    _integer(milliseconds, "milliseconds")
    exact = Fraction(milliseconds * _sample_rate(sample_rate), 1000)
    if exact.denominator != 1:
        raise TimebaseError(f"{milliseconds} ms is not a whole number of samples")
    return exact.numerator


def decimal_to_int(value, scale: int) -> int:
    """A non-negative decimal ("3.32", Decimal, int) scaled to an integer unit,
    half up. For seconds recorded as text by older code; floats are refused, so
    a caller converting one has to say how (`repr` keeps its shortest spelling)."""
    _integer(scale, "scale", 1)
    if isinstance(value, bool) or isinstance(value, float):
        raise TimebaseError("pass a decimal string, not a float")
    if isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, Decimal):
        number = value
    elif isinstance(value, str):
        try:
            number = Decimal(value.strip())
        except InvalidOperation:
            raise TimebaseError(f"{value!r} is not a decimal number") from None
    else:
        raise TimebaseError(f"cannot read a decimal from {type(value).__name__}")
    if not number.is_finite() or number < 0:
        raise TimebaseError(f"{value!r} must be a finite, non-negative number")
    return int((number * scale).to_integral_value(rounding=ROUND_HALF_UP))


def cut_frames(boundaries, rate: FrameRate, sample_rate: int = SAMPLE_RATE) -> tuple:
    """Frame cuts for shot boundaries given as cumulative sample positions.

    `boundaries` starts at 0 and ends at the total narration length, one more
    entry than there are shots. Interior cuts use `interior_cut`; the last uses
    `end_frame`. Raises if a shot would round to nothing.
    """
    points = list(boundaries)
    if len(points) < 2:
        raise TimebaseError("a timeline needs at least one shot")
    for index, value in enumerate(points):
        _integer(value, f"boundary {index}")
    if points[0] != 0:
        raise TimebaseError("the first boundary must be sample 0")
    for index in range(1, len(points)):
        if points[index] <= points[index - 1]:
            raise TimebaseError(f"boundary {index} does not advance")
    cuts = [0]
    cuts.extend(interior_cut(value, rate, sample_rate) for value in points[1:-1])
    cuts.append(end_frame(points[-1], rate, sample_rate))
    for index in range(1, len(cuts)):
        if cuts[index] <= cuts[index - 1]:
            raise TimebaseError(f"shot {index} is shorter than one frame after rounding")
    return tuple(cuts)


def ranges_from_cuts(cuts) -> tuple:
    """Half-open (start, end) frame ranges between consecutive cuts."""
    points = list(cuts)
    return tuple((points[index], points[index + 1]) for index in range(len(points) - 1))


def shot_index_for_frame(cuts, frame: int) -> int:
    """Which shot a frame belongs to. The reverse of the plan's frame ranges."""
    _integer(frame, "frame")
    points = list(cuts)
    if len(points) < 2 or frame >= points[-1]:
        raise TimebaseError(f"frame {frame} is outside the timeline")
    return bisect_right(points, frame) - 1
