"""The timeline contract: integer frames cut from cumulative narration samples.

FIRST-PARTY TEST (Pshots P0). docs/pshots/EDITPLAN_V1.md §2, rules T1-T9.

The measured case: four shots of 3.32, 4.32, 2.72 and 2.72 seconds. Rounded
one at a time they come to 394 frames, 53.3 ms longer than the narration;
cut from cumulative samples every interior cut is within half a frame and
the end is 393 frames, padded with 20 ms of silence.
"""

import random
from decimal import Decimal
from fractions import Fraction

import pytest

import pshots
from pshots import FrameRate, TimebaseError

RATE = FrameRate(30, 1)
SECONDS = ("3.32", "4.32", "2.72", "2.72")


def _cumulative(values):
    total, points = 0, [0]
    for value in values:
        total += value
        points.append(total)
    return points


def test_round_half_up_table():
    cases = {Fraction(1, 2): 1, Fraction(3, 2): 2, Fraction(12, 5): 2, Fraction(13, 5): 3,
             Fraction(-1, 2): 0, Fraction(199, 2): 100, 7: 7}
    for value, expected in cases.items():
        assert pshots.round_half_up(value) == expected
    with pytest.raises(TimebaseError):
        pshots.round_half_up(0.5)


def test_per_shot_rounding_drifts_and_cumulative_cuts_do_not():
    samples = [pshots.decimal_to_int(value, 48_000) for value in SECONDS]
    assert samples == [159_360, 207_360, 130_560, 130_560]

    # Today's renderer: each shot rounded on its own.
    legacy = [pshots.round_half_up(Fraction(s * 30, 48_000)) for s in samples]
    assert legacy == [100, 130, 82, 82]
    narration = Fraction(sum(samples), 48_000)
    drift_ms = (Fraction(sum(legacy), 30) - narration) * 1000
    assert drift_ms == Fraction(160, 3)           # +53.33 ms

    boundaries = _cumulative(samples)
    cuts = pshots.cut_frames(boundaries, RATE)
    assert cuts == (0, 100, 229, 311, 393)
    assert [end - start for start, end in pshots.ranges_from_cuts(cuts)] == [100, 129, 82, 82]
    for boundary, cut in zip(boundaries[1:-1], cuts[1:-1]):
        assert abs(cut - pshots.frame_position(boundary, RATE)) <= Fraction(1, 2)

    frames = cuts[-1]
    mix = pshots.audio_samples_for_frames(frames, RATE)
    assert mix == 393 * 1600 == 628_800
    assert mix - boundaries[-1] == 960                 # 20 ms of padded silence, never a trim


@pytest.mark.parametrize("rate", sorted(pshots.ALLOWED_FRAME_RATES))
def test_error_bounds_hold_for_any_shot_list(rate):
    fps = FrameRate(*rate)
    samples_per_frame = Fraction(48_000 * fps.den, fps.num)
    generator = random.Random(20260915 + rate[0])
    for _ in range(1500):
        lengths = [pshots.ms_to_samples(generator.randint(1400, 8000))
                   for _ in range(generator.randint(1, 20))]
        boundaries = _cumulative(lengths)
        cuts = pshots.cut_frames(boundaries, fps)
        for boundary, cut in zip(boundaries[1:-1], cuts[1:-1]):
            assert abs(cut - pshots.frame_position(boundary, fps)) <= Fraction(1, 2)
        position = pshots.frame_position(boundaries[-1], fps)
        assert 0 <= cuts[-1] - position < 1
        assert all(end > start for start, end in pshots.ranges_from_cuts(cuts))
        mix = pshots.audio_samples_for_frames(cuts[-1], fps)
        assert 0 <= mix - boundaries[-1] < samples_per_frame + 1


def test_audio_length_rounding_at_ntsc_rate():
    ntsc = FrameRate(30000, 1001)
    assert pshots.audio_samples_for_frames(3, ntsc) == 4805        # 3 x 1601.6
    assert pshots.audio_samples_for_frames(1, RATE) == 1600


def test_milliseconds_and_decimals_convert_exactly():
    assert pshots.ms_to_samples(2720) == 130_560
    assert pshots.decimal_to_int("3.32", 48_000) == 159_360
    assert pshots.decimal_to_int("2.5005", 1000) == 2501            # half up
    assert pshots.decimal_to_int(Decimal("1.84"), 1_000_000) == 1_840_000
    assert pshots.decimal_to_int(3, 1000) == 3000
    for bad in (3.32, True, "-1", "abc", "NaN", None):
        with pytest.raises(TimebaseError):
            pshots.decimal_to_int(bad, 1000)


def test_frame_rates_are_rational_and_allowed():
    assert FrameRate(30000, 1001).frame_seconds == Fraction(1001, 30000)
    assert FrameRate.from_mapping({"num": 25, "den": 1}) == FrameRate(25, 1)
    for num, den in ((31, 1), (0, 1), (30, 0), (60, 2)):
        with pytest.raises(TimebaseError):
            FrameRate(num, den)
    with pytest.raises(TimebaseError):
        FrameRate(29.97, 1)
    with pytest.raises(TimebaseError):
        FrameRate.from_mapping({"num": 30, "den": 1, "extra": 0})


def test_cut_frames_refuses_timelines_it_cannot_represent():
    with pytest.raises(TimebaseError):
        pshots.cut_frames([0], RATE)
    with pytest.raises(TimebaseError):
        pshots.cut_frames([10, 20], RATE)
    with pytest.raises(TimebaseError):
        pshots.cut_frames([0, 1600, 1600], RATE)
    with pytest.raises(TimebaseError):
        pshots.cut_frames([0, 1600.0], RATE)
    # A final shot of a third of a frame rounds into its neighbour.
    with pytest.raises(TimebaseError):
        pshots.cut_frames([0, 16_960, 17_000], RATE)
    with pytest.raises(TimebaseError):
        pshots.interior_cut(1600, RATE, sample_rate=44_100)


def test_frames_map_back_to_their_shot():
    cuts = (0, 100, 229, 311, 393)
    assert [pshots.shot_index_for_frame(cuts, f) for f in (0, 99, 100, 228, 229, 311, 392)] \
        == [0, 0, 1, 1, 2, 3, 3]
    with pytest.raises(TimebaseError):
        pshots.shot_index_for_frame(cuts, 393)
