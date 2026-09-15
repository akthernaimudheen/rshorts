"""Cadence: exact frame/timestamp correspondence is the gate, avg_frame_rate is not.

FIRST-PARTY TEST (Pshots P0). docs/pshots/EDITPLAN_V1.md §5, rules V1-V8.

The fixtures are timestamp lists recorded on 2026-09-15 from real encodes -
four faceless shot segments joined by the concat demuxer, once with libx264
and once with NVENC, and a delivered production export. Timestamps only.
"""

import json
import os
from fractions import Fraction

import pytest

import pshots
from pshots import FrameRate, TimebaseError

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "pshots_cadence")


def load(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as handle:
        return json.load(handle)


def judge(fixture, *, pts=None, rate=None, frames=None, end=None, **extra):
    return pshots.evaluate_cadence(
        fixture["pts"] if pts is None else pts,
        time_base=tuple(fixture["time_base"]),
        frame_rate=rate or fixture["frame_rate"],
        expected_frames=fixture["frames"] if frames is None else frames,
        end_pts=fixture["end_pts"] if end is None else end,
        reported_avg_frame_rate=fixture["reported_avg_frame_rate"],
        reported_r_frame_rate=fixture["reported_r_frame_rate"],
        **extra)


def test_libx264_join_is_exact():
    fixture = load("x264_concat_copy_30fps.json")
    report = judge(fixture)
    assert report.passed
    assert report.frames == 394
    assert report.max_deviation_ticks == 0
    assert report.frame_duration_ticks == 512
    assert report.check("output.cadence_exact").passed


def test_nvenc_join_passes_although_its_average_rate_is_not_30():
    fixture = load("nvenc_concat_copy_30fps.json")
    assert fixture["reported_avg_frame_rate"] == "6051840/201713"
    steps = [b - a for a, b in zip(fixture["pts"], fixture["pts"][1:])]
    assert sorted(set(steps)) == [507, 512] and steps.count(507) == 3

    report = judge(fixture)
    assert report.passed, report.checks
    assert report.max_deviation_ticks == 15              # three joins, 5 ticks each: ~1 ms
    exact = report.check("output.cadence_exact")
    assert exact.severity == "warning" and not exact.passed
    assert report.diagnostics["reported_avg_frame_rate"] == "6051840/201713"


def test_a_delivered_production_export_is_exact():
    fixture = load("production_final_30fps.json")
    report = judge(fixture)
    assert report.passed
    assert report.max_deviation_ticks == 0
    assert report.frames == fixture["frames"]


def test_average_rate_string_never_gates():
    fixture = load("x264_concat_copy_30fps.json")
    fixture["reported_avg_frame_rate"] = "1/1"
    fixture["reported_r_frame_rate"] = "garbage"
    assert judge(fixture).passed


def test_a_dropped_frame_fails():
    fixture = load("x264_concat_copy_30fps.json")
    pts = fixture["pts"][:200] + fixture["pts"][201:]
    report = judge(fixture, pts=pts)
    assert not report.passed
    assert not report.check("output.frame_count").passed
    assert not report.check("output.cadence").passed


def test_a_duplicated_frame_fails_either_way_it_is_timed():
    fixture = load("x264_concat_copy_30fps.json")
    repeated = fixture["pts"][:150] + [fixture["pts"][149]] + fixture["pts"][150:]
    report = judge(fixture, pts=repeated)
    assert not report.passed
    assert not report.check("output.timestamps_increasing").passed

    retimed = [index * 512 for index in range(395)]
    report = judge(fixture, pts=retimed, end=395 * 512)
    assert not report.passed
    assert not report.check("output.frame_count").passed
    assert not report.check("output.end").passed


def test_the_expected_rate_comes_from_the_plan():
    tick = Fraction(1, 15_360)
    twenty_five = [pshots.round_half_up(Fraction(index, 25) / tick) for index in range(250)]
    base = {"time_base": [1, 15_360], "frames": 250,
            "end_pts": pshots.round_half_up(Fraction(250, 25) / tick),
            "reported_avg_frame_rate": "25/1", "reported_r_frame_rate": "25/1",
            "frame_rate": {"num": 30, "den": 1}}
    assert not judge(base, pts=twenty_five).passed
    report = judge(base, pts=twenty_five, rate=FrameRate(25, 1))
    assert report.passed
    assert report.max_deviation_ticks <= 1


def test_a_late_start_fails():
    fixture = load("x264_concat_copy_30fps.json")
    shifted = [stamp + 512 for stamp in fixture["pts"]]
    report = judge(fixture, pts=shifted, end=fixture["end_pts"] + 512)
    assert not report.check("output.start").passed
    assert report.check("output.cadence").passed


def test_empty_and_malformed_input():
    fixture = load("x264_concat_copy_30fps.json")
    report = judge(fixture, pts=[])
    assert not report.passed and report.frames == 0
    with pytest.raises(TimebaseError):
        pshots.evaluate_cadence([0, 512], time_base=(0, 1), frame_rate=FrameRate(30, 1),
                                expected_frames=2)
    with pytest.raises(TimebaseError):
        pshots.evaluate_cadence([0.0, 512.0], time_base=(1, 15_360),
                                frame_rate=FrameRate(30, 1), expected_frames=2)
    with pytest.raises(TimebaseError):
        pshots.evaluate_cadence([0], time_base=(1, 15_360), frame_rate={"num": 29.97, "den": 1},
                                expected_frames=1)
