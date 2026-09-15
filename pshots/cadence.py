"""cadence.py — does a video's timing match its plan, frame by frame.

FIRST-PARTY MODULE (Pshots P0). docs/pshots/EDITPLAN_V1.md §5.

THE INVARIANT
-------------
Exactly `expected_frames` frames, each presented within half a frame of the
time its index says, at the frame rate the PLAN declares - never a rate this
module assumes.

WHAT IS NOT A GATE
------------------
`avg_frame_rate` is frames divided by container duration, and an encoder's
edit list can shorten that duration without moving a frame. NVENC shot
segments joined by the concat demuxer land every join 5 ticks (0.33 ms)
early; the joined track reports 6051840/201713 while all 394 frames are
present and in order (measured 2026-09-15). Gating on that string would reject
valid output. The reported rates are kept as diagnostics, where a person can
still read them.

Pure: it judges a list of presentation timestamps that somebody else read, in
presentation order.
"""

import math
from dataclasses import dataclass, field
from fractions import Fraction

from .timebase import FrameRate, TimebaseError

ERROR = "error"
WARNING = "warning"


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    severity: str        # "error" gates the result; "warning" is recorded only
    expected: str
    actual: str


@dataclass(frozen=True)
class CadenceReport:
    passed: bool
    checks: tuple
    frames: int
    frame_duration_ticks: Fraction
    max_deviation_ticks: int
    diagnostics: dict = field(default_factory=dict)

    def check(self, name: str) -> Check:
        for item in self.checks:
            if item.name == name:
                return item
        raise KeyError(name)


def _time_base(value) -> Fraction:
    if (isinstance(value, (tuple, list)) and len(value) == 2
            and all(type(part) is int and part > 0 for part in value)):
        return Fraction(value[0], value[1])
    if isinstance(value, Fraction) and value > 0:
        return value
    raise TimebaseError("time_base must be a (num, den) pair of positive integers")


def _text(value: Fraction) -> str:
    return str(value.numerator) if value.denominator == 1 else str(value)


def evaluate_cadence(pts, *, time_base, frame_rate, expected_frames: int,
                     end_pts: int | None = None, expected_start_pts: int | None = 0,
                     reported_avg_frame_rate: str | None = None,
                     reported_r_frame_rate: str | None = None) -> CadenceReport:
    """Judge presentation timestamps (integer ticks of `time_base` seconds)
    against a plan's frame rate and frame count."""
    tick = _time_base(time_base)
    rate = frame_rate if isinstance(frame_rate, FrameRate) else FrameRate.from_mapping(frame_rate)
    if type(expected_frames) is not int or expected_frames < 1:
        raise TimebaseError("expected_frames must be a positive integer")
    stamps = list(pts)
    if any(type(stamp) is not int for stamp in stamps):
        raise TimebaseError("timestamps must be integers")

    duration = rate.frame_seconds / tick          # ticks per frame, exact
    half = duration / 2
    checks = [Check("output.frame_count", len(stamps) == expected_frames, ERROR,
                    str(expected_frames), str(len(stamps)))]
    worst = Fraction(0)

    if not stamps:
        checks.append(Check("output.timestamps_increasing", False, ERROR,
                            "strictly increasing", "no frames"))
        checks.append(Check("output.cadence", False, ERROR,
                            f"each frame within {_text(half)} ticks of its index", "no frames"))
    else:
        repeat = next((index for index in range(1, len(stamps))
                       if stamps[index] <= stamps[index - 1]), None)
        checks.append(Check("output.timestamps_increasing", repeat is None, ERROR,
                            "strictly increasing",
                            "strictly increasing" if repeat is None
                            else f"frame {repeat} does not advance"))
        origin = stamps[0]
        worst_index = 0
        for index, stamp in enumerate(stamps):
            deviation = abs(stamp - origin - index * duration)
            if deviation > worst:
                worst, worst_index = deviation, index
        checks.append(Check("output.cadence", worst < half, ERROR,
                            f"each frame within {_text(half)} ticks of its index",
                            f"max {_text(worst)} ticks, at frame {worst_index}"))
        if expected_start_pts is not None:
            if type(expected_start_pts) is not int:
                raise TimebaseError("expected_start_pts must be an integer or None")
            offset = abs(origin - expected_start_pts)
            checks.append(Check("output.start", offset < half, ERROR,
                                f"first frame within {_text(half)} ticks of {expected_start_pts}",
                                str(origin)))
        if end_pts is not None:
            if type(end_pts) is not int:
                raise TimebaseError("end_pts must be an integer or None")
            target = origin + expected_frames * duration
            checks.append(Check("output.end", abs(end_pts - target) < half, ERROR,
                                f"ends within {_text(half)} ticks of {_text(target)}",
                                str(end_pts)))
        checks.append(Check("output.cadence_exact", worst == 0, WARNING,
                            "0 ticks", f"{_text(worst)} ticks"))

    diagnostics = {"frame_duration_ticks": _text(duration),
                   "frame_rate": str(rate), "time_base": _text(tick)}
    if reported_avg_frame_rate is not None:
        diagnostics["reported_avg_frame_rate"] = str(reported_avg_frame_rate)
    if reported_r_frame_rate is not None:
        diagnostics["reported_r_frame_rate"] = str(reported_r_frame_rate)

    return CadenceReport(
        passed=all(check.passed for check in checks if check.severity == ERROR),
        checks=tuple(checks),
        frames=len(stamps),
        frame_duration_ticks=duration,
        max_deviation_ticks=math.ceil(worst),
        diagnostics=diagnostics)
