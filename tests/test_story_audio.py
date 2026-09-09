"""Narration first, music second, effects third — and the licence recorded.

FIRST-PARTY TEST.

Two things here are not really about audio. The first is that a development
bed must never be mistaken for production music: the whole point of
synthesising one is to exercise the mix, and a system that cannot tell the
difference afterwards has quietly published a video with a sine drone under
it. The second is that a music licence is part of the export's provenance,
because "may this be monetised" has to be answerable from the video.

These render real ffmpeg output. They are slower than the rest of the suite
and they are worth it: every failure this catches was a filter graph that
looked correct and produced nothing.
"""

import os

import pytest

import audio_mix
import music_catalog
import sfx
import story_overlay
import story_style
import story_timeline
from faceless_local import _Beat, _Script

CURIOSITY = story_style.CINEMATIC_CURIOSITY
CLASSIC = story_style.CLASSIC


def _timeline(count=7, each=6.0):
    script = _Script(title="t", hook="h",
                     beats=[_Beat(narration=f"line {i} of the story here",
                                  visual_query="a thing") for i in range(count)])
    planned = story_timeline.plan(script, CURIOSITY)
    return story_timeline.measure(planned, [each] * count, CURIOSITY)


@pytest.fixture()
def voice(tmp_path):
    """Twelve seconds of speech-shaped noise to duck against."""
    import subprocess
    path = str(tmp_path / "voice.wav")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", "sine=frequency=200:duration=12", "-af", "volume=0.4",
         "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", path], check=True)
    return path


# --------------------------------------------------------------------------- #
# the catalogue
# --------------------------------------------------------------------------- #

def test_a_track_without_a_licence_is_not_eligible(tmp_path, monkeypatch):
    """Guessing a licence is how an unlicensed track reaches a published
    video. A row missing one is dropped, not repaired."""
    monkeypatch.setattr(music_catalog, "MUSIC_DIR", str(tmp_path))
    monkeypatch.setattr(music_catalog, "CATALOG_PATH",
                        str(tmp_path / "music_catalog.json"))
    (tmp_path / "bed.wav").write_bytes(b"RIFF" + b"\0" * 2000)
    (tmp_path / "music_catalog.json").write_text(
        '{"tracks": [{"id": "a", "file": "bed.wav", "mood": "dark_cinematic"}]}')
    assert music_catalog.catalogue() == []


def test_a_track_whose_file_is_missing_is_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(music_catalog, "MUSIC_DIR", str(tmp_path))
    monkeypatch.setattr(music_catalog, "CATALOG_PATH",
                        str(tmp_path / "music_catalog.json"))
    (tmp_path / "music_catalog.json").write_text(
        '{"tracks": [{"id": "a", "file": "gone.wav", "license": "CC0"}]}')
    assert music_catalog.catalogue() == []


def test_a_catalogue_entry_cannot_escape_the_music_directory(tmp_path,
                                                             monkeypatch):
    monkeypatch.setattr(music_catalog, "MUSIC_DIR", str(tmp_path))
    monkeypatch.setattr(music_catalog, "CATALOG_PATH",
                        str(tmp_path / "music_catalog.json"))
    (tmp_path / "music_catalog.json").write_text(
        '{"tracks": [{"id": "a", "file": "../../etc/passwd", '
        '"license": "CC0"}]}')
    assert music_catalog.catalogue() == []


def test_a_valid_track_is_chosen_by_mood_and_length(tmp_path, monkeypatch):
    monkeypatch.setattr(music_catalog, "MUSIC_DIR", str(tmp_path))
    monkeypatch.setattr(music_catalog, "CATALOG_PATH",
                        str(tmp_path / "music_catalog.json"))
    for name in ("short.wav", "right.wav", "wrong_mood.wav"):
        (tmp_path / name).write_bytes(b"RIFF" + b"\0" * 2000)
    (tmp_path / "music_catalog.json").write_text("""{"tracks": [
      {"id":"short","file":"short.wav","mood":"dark_cinematic",
       "license":"CC0","commercial_use":true,"duration":10},
      {"id":"right","file":"right.wav","mood":"dark_cinematic",
       "license":"CC0","commercial_use":true,"duration":120},
      {"id":"wrong","file":"wrong_mood.wav","mood":"cosmic_ambient",
       "license":"CC0","commercial_use":true,"duration":120}]}""")
    chosen = music_catalog.choose("dark_cinematic", 60.0)
    assert chosen["id"] == "right"
    assert music_catalog.production_ready() is True


def test_a_track_that_forbids_commercial_use_is_never_chosen(tmp_path,
                                                             monkeypatch):
    monkeypatch.setattr(music_catalog, "MUSIC_DIR", str(tmp_path))
    monkeypatch.setattr(music_catalog, "CATALOG_PATH",
                        str(tmp_path / "music_catalog.json"))
    (tmp_path / "a.wav").write_bytes(b"RIFF" + b"\0" * 2000)
    (tmp_path / "music_catalog.json").write_text(
        '{"tracks": [{"id":"a","file":"a.wav","license":"CC-BY-NC",'
        '"commercial_use":false,"duration":120}]}')
    assert music_catalog.choose("dark_cinematic", 60.0) is None


# --------------------------------------------------------------------------- #
# the development bed is labelled everywhere
# --------------------------------------------------------------------------- #

def test_the_development_bed_says_it_is_not_production_music(tmp_path):
    track = music_catalog.synthesise(str(tmp_path / "bed.wav"), 8.0,
                                     reveal_at=5.0)
    assert track is not None
    assert track["synthetic"] is True
    assert track["id"] == music_catalog.SYNTHETIC
    assert os.path.getsize(track["path"]) > 10_000


def test_production_ready_is_false_without_a_catalogue(tmp_path, monkeypatch):
    monkeypatch.setattr(music_catalog, "CATALOG_PATH",
                        str(tmp_path / "nothing.json"))
    assert music_catalog.production_ready() is False


def test_the_credit_carries_the_licence_into_provenance(tmp_path):
    track = music_catalog.synthesise(str(tmp_path / "b.wav"), 5.0, reveal_at=3)
    credit = music_catalog.credit(track)
    assert credit["kind"] == "music"
    assert credit["license"]
    assert credit["synthetic"] is True


def test_synthetic_beds_can_be_refused(tmp_path, monkeypatch):
    """An operator who would rather ship silence than a sine drone."""
    monkeypatch.setenv("STORY_MUSIC_ALLOW_SYNTHETIC", "false")
    monkeypatch.setattr(music_catalog, "CATALOG_PATH",
                        str(tmp_path / "nothing.json"))
    assert music_catalog.bed_for(_timeline(), CURIOSITY,
                                 str(tmp_path / "bed.wav")) is None


def test_a_style_with_no_mood_gets_no_music(tmp_path):
    assert music_catalog.bed_for(_timeline(), CLASSIC,
                                 str(tmp_path / "bed.wav")) is None


# --------------------------------------------------------------------------- #
# effects
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("cue", sorted(sfx.CUES))
def test_every_cue_actually_renders(cue, tmp_path):
    """`highpass` takes no `eval` option in this ffmpeg, so the obvious riser
    silently produced no file at all. Each cue is rendered rather than
    assumed."""
    path = sfx.render(cue, str(tmp_path / f"{cue}.wav"), intensity=0.9)
    assert path and os.path.getsize(path) > 1000, cue


def test_an_unknown_cue_is_not_an_error(tmp_path):
    assert sfx.render("nonsense", str(tmp_path / "x.wav")) is None


def test_effects_can_be_switched_off(tmp_path, monkeypatch):
    monkeypatch.setenv("STORY_SFX_ENABLED", "false")
    assert sfx.build([{"at": 0, "cue": "shimmer"}], str(tmp_path)) == []


def test_cue_levels_stay_under_the_narration():
    """An effect louder than speech is not punctuation."""
    for spec in sfx.CUES.values():
        assert spec["gain"] <= 0.3


# --------------------------------------------------------------------------- #
# the mix
# --------------------------------------------------------------------------- #

def test_the_mix_places_music_and_effects_and_measures_itself(voice, tmp_path):
    timeline = _timeline(count=4, each=3.0)
    bed = music_catalog.synthesise(str(tmp_path / "bed.wav"), 12.0,
                                   reveal_at=8.0)
    cues = sfx.build(timeline.sfx_events(), str(tmp_path / "sfx"))
    report = audio_mix.build(
        voice, str(tmp_path / "mix.wav"), music=bed, sfx_events=cues,
        music_curve=timeline.curve("music_intensity"), total=12.0)
    assert report["ok"] is True
    assert report["music"] is True
    assert report["sfx"] == len(cues) > 0
    assert report["ducking"] in ("sidechain", "static")
    assert report["loudness"].get("integratedLufs") is not None


def test_the_mix_does_not_clip(voice, tmp_path):
    bed = music_catalog.synthesise(str(tmp_path / "bed.wav"), 12.0,
                                   reveal_at=8.0)
    report = audio_mix.build(voice, str(tmp_path / "mix.wav"), music=bed,
                             total=12.0)
    assert not audio_mix.clipping(report.get("loudness") or {})


def test_the_mix_keeps_real_headroom_not_just_avoids_clipping(voice, tmp_path):
    """A measured render came back at exactly 0.0 dBTP - technically not over,
    and exactly where a lossy encoder turns transients into distortion on the
    phone speakers this is watched on. Single-pass loudnorm only estimates its
    gain, so the ceiling is enforced after it rather than trusted."""
    bed = music_catalog.synthesise(str(tmp_path / "bed.wav"), 12.0,
                                   reveal_at=8.0)
    cues = sfx.build([{"at": 6.0, "cue": "deep_impact", "intensity": 1.0}],
                     str(tmp_path / "sfx"))
    report = audio_mix.build(voice, str(tmp_path / "mix.wav"), music=bed,
                             sfx_events=cues, total=12.0)
    peak = (report.get("loudness") or {}).get("truePeakDb")
    assert peak is not None and peak <= -0.5, peak


def test_narration_alone_still_gets_normalised(voice, tmp_path):
    report = audio_mix.build(voice, str(tmp_path / "mix.wav"), total=12.0)
    assert report["ok"] is True and report["music"] is False
    assert report["loudness"].get("integratedLufs") is not None


def test_a_failed_mix_falls_back_to_the_narration(tmp_path):
    """A video with plain narration is a video; a failed mux is not."""
    report = audio_mix.build(str(tmp_path / "missing.wav"),
                             str(tmp_path / "out.wav"), total=5.0)
    assert report["ok"] is False


def test_the_music_curve_steps_at_beat_boundaries():
    expression = audio_mix._curve_expression(
        [(0.0, 0.2), (5.0, 0.2), (5.0, 0.9), (10.0, 0.9)])
    assert "between(t,0.000,5.000)*0.200" in expression
    assert "between(t,5.000,10.000)*0.900" in expression


def test_the_bed_never_reaches_full_level():
    """Music sits under speech by construction, not by hoping the source was
    quiet."""
    assert CURIOSITY.music_bed_db < -12


# --------------------------------------------------------------------------- #
# the frame
# --------------------------------------------------------------------------- #

def test_a_headline_never_loses_a_word():
    """The greedy version dropped whatever did not fit, which changed what the
    headline said."""
    for text in ("One tiny molecule can temporarily change your brain",
                 "Your brain is hiding something from you right now",
                 "Short one"):
        lines = story_overlay.wrap(text)
        assert " ".join(lines).split() == text.split()
        assert len(lines) <= 2


def test_the_band_leaves_room_above_and_below():
    geometry = story_overlay.band_geometry(CURIOSITY)
    assert geometry["top"] > 100 and geometry["bottom"] > 100
    assert geometry["video_height"] < 1920
    assert geometry["top"] + geometry["video_height"] + geometry["bottom"] == 1920


def test_the_caption_margin_is_in_ass_units_not_pixels():
    """The renderer works in a virtual 288-high space and clamps the margin to
    200. A pixel value - 270, correct for a 1920 frame - was clamped to 200,
    which is 69% of the way up, and the captions landed on the headline. Only
    visible by looking at a frame."""
    margin = story_overlay.caption_margin(CURIOSITY)
    assert 0 < margin <= 200, margin
    # Above the bottom band, expressed as a fraction of the frame.
    fraction = story_overlay.band_geometry(CURIOSITY)["bottom"] / story_overlay.H
    assert margin > story_overlay.ASS_PLAY_RES_Y * fraction
    # And nowhere near the middle of the picture.
    assert margin < story_overlay.ASS_PLAY_RES_Y * 0.35


def test_captions_never_grow_past_a_readable_size():
    """Font size is a percentage of frame height here too. 28 filled three
    lines and covered the shot."""
    import story_captions
    from faceless_local import FACELESS_CAPTION_STYLE
    timeline = _timeline()
    plan = story_captions.plan(FACELESS_CAPTION_STYLE,
                               _Script(title="t", hook="h", beats=[]),
                               timeline, CURIOSITY)
    assert plan["font_size"] <= 22
    assert plan["font_size"] > FACELESS_CAPTION_STYLE["font_size"]


def test_the_classic_layout_is_untouched():
    assert story_overlay.banded(CLASSIC) is False
    assert story_overlay.caption_margin(CLASSIC) == 0


def test_the_overlay_returns_the_source_when_there_is_nothing_to_draw(tmp_path):
    source = str(tmp_path / "v.mp4")
    assert story_overlay.apply(source, str(tmp_path / "out.mp4"),
                               style=CURIOSITY) == source


def test_the_overlay_returns_the_source_for_an_unbanded_style(tmp_path):
    source = str(tmp_path / "v.mp4")
    assert story_overlay.apply(source, str(tmp_path / "out.mp4"),
                               style=CLASSIC, headline="anything") == source


def test_the_headline_is_actually_burned_in(tmp_path):
    """It existed only in a metadata field for the life of the pipeline."""
    import subprocess
    source = str(tmp_path / "v.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
         "-i", "color=c=navy:s=1080x1920:d=2", "-r", "30",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", source], check=True)
    out = story_overlay.apply(source, str(tmp_path / "framed.mp4"),
                              style=CURIOSITY,
                              headline="One tiny thing changes everything",
                              retention="wait for the end")
    assert out != source
    assert os.path.getsize(out) > 1000
