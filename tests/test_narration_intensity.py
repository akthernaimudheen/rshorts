"""The intensity curve has to reach the audio.

FIRST-PARTY TEST.

`narration_intensity` has been on every role profile since the style was
written - 0.35 on the hook's setup, rising to 0.92 on the reveal - and it was
carried through the timeline and applied to nothing at all. A designed dynamic
curve that went nowhere.

What that costs is measurable. A finished export came back at a loudness range
of 2.3 LU, which is what "the narration has no energy" is once you measure it:
every sentence at the same level, including the one the whole video was built
to arrive at. For comparison, a competitor's export of the same shape measured
2.6 LU - so this is not a gap we were behind on, it is one nobody had closed.

The narrator cannot be asked to lean in, so the mix leans in for it.
"""

import subprocess

import pytest

import faceless_local
import story_style


def _has_ffmpeg():
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, timeout=20)
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# the curve
# --------------------------------------------------------------------------- #

def _planned(intensity):
    class _P:
        narration_intensity = intensity
    return _P()


def test_the_reveal_is_louder_than_the_setup():
    style = story_style.get("cinematic_curiosity")
    hook = faceless_local._intensity_gain(style.role_profiles["hook"])
    reveal = faceless_local._intensity_gain(style.role_profiles["reveal"])
    assert reveal > hook
    assert reveal - hook > 3.0, "under three decibels is not a difference"


def test_the_range_is_deliberately_small():
    """Four and a half decibels is the difference between a read with shape and
    one that drones. Twelve would be the difference between a reveal and a beat
    nobody can hear on a phone on a bus, which is where this is watched."""
    style = story_style.get("cinematic_curiosity")
    gains = [faceless_local._intensity_gain(profile)
             for profile in style.role_profiles.values()]
    assert max(gains) - min(gains) <= 6.0
    assert max(gains) <= 2.5 and min(gains) >= -3.0


def test_the_curve_is_centred_so_overall_loudness_barely_moves():
    """Only the RELATIONSHIP between beats should change. The mix normalises to
    the same target afterwards either way."""
    style = story_style.get("cinematic_curiosity")
    roles = story_style.plan_roles(style, 7)
    gains = [faceless_local._intensity_gain(style.role_profiles[role])
             for role in roles]
    assert abs(sum(gains) / len(gains)) < 1.0


def test_a_beat_with_no_plan_is_untouched():
    """The classic style has no role profiles, so every existing job renders at
    exactly the level it always did."""
    assert faceless_local._intensity_gain(None) == 0.0
    assert faceless_local._intensity_gain(_planned(None)) == 0.0


def test_an_absurd_intensity_cannot_produce_an_absurd_level():
    assert faceless_local._intensity_gain(_planned(99.0)) <= 2.5
    assert faceless_local._intensity_gain(_planned(-99.0)) >= -3.0


def test_the_gain_is_applied_where_the_beat_is_padded():
    import inspect
    source = inspect.getsource(faceless_local.synth_voice)
    assert "_intensity_gain(" in source
    assert "volume=" in source


def test_the_mix_does_not_level_the_curve_back_out():
    """The stage that made the first version of this work worthless.

    `dynaudnorm` is the first thing the mix does to the narration, and at the
    previous f=200:g=5 it smoothed its gain inside a single second - fast
    enough to level one SENTENCE against the next, which is precisely the
    dynamic range a delivery is made of. Measured on real narration stems, the
    intensity curve added 2.0 LU and this filter handed back 0.4 of it.

    `g` is the smoothing window in frames. It has to stay long enough that the
    normaliser corrects slow drift across a minute of speech and not the
    relationship between one line and the next.
    """
    import inspect

    import audio_mix
    source = inspect.getsource(audio_mix.build)
    setting = [part for part in source.split() if "dynaudnorm" in part][0]
    window = int(setting.split("g=", 1)[1].split(":", 1)[0])
    assert window >= 31, (
        f"dynaudnorm g={window} re-levels sentence against sentence and "
        "erases the story's intensity curve")


# --------------------------------------------------------------------------- #
# and it actually changes the measurement
# --------------------------------------------------------------------------- #

@pytest.mark.skipif(not _has_ffmpeg(), reason="ffmpeg not available")
def test_the_curve_raises_the_loudness_range(tmp_path):
    """The claim, measured. Same source seven times over; the only difference
    is the curve, so any change in loudness range comes from the curve alone.

    Loudness range is the right measure here and integrated loudness is not:
    the point is not that the video gets louder - it must not - but that its
    quiet parts and loud parts stop being the same.
    """
    style = story_style.get("cinematic_curiosity")
    roles = story_style.plan_roles(style, 7)
    gains = [faceless_local._intensity_gain(style.role_profiles[role])
             for role in roles]

    def build(name, apply_curve):
        parts = []
        for index, gain in enumerate(gains):
            part = tmp_path / f"{name}_{index}.wav"
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                 "sine=frequency=180:duration=4,tremolo=f=5:d=0.6",
                 "-af", f"volume={gain:.2f}dB" if apply_curve else "anull",
                 "-ar", "48000", "-ac", "1", str(part)], check=True, timeout=60)
            parts.append(part)
        listing = tmp_path / f"{name}.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for p in parts))
        joined = tmp_path / f"{name}.wav"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat",
                        "-safe", "0", "-i", str(listing), "-c", "copy",
                        str(joined)], check=True, timeout=60)
        report = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-i", str(joined),
             "-af", "ebur128", "-f", "null", "-"],
            capture_output=True, text=True, timeout=120).stderr
        summary = report.split("Summary:", 1)[1]
        lra = float(summary.split("LRA:", 1)[1].split("LU", 1)[0])
        loudness = float(summary.split("I:", 1)[1].split("LUFS", 1)[0])
        return lra, loudness

    flat_lra, flat_loudness = build("flat", False)
    curved_lra, curved_loudness = build("curved", True)

    assert flat_lra < 1.0, "the control has to actually be flat"
    assert curved_lra > 3.0, f"the curve did not survive: {curved_lra} LU"
    # And the video is not simply louder, which would be a different change
    # wearing this one's clothes.
    assert abs(curved_loudness - flat_loudness) < 1.5
