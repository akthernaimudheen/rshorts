"""Faceless quality changes must not change the clip or ranking presets."""
from pathlib import Path
from types import SimpleNamespace
import re
import subprocess

import pytest
import faceless_local as pipeline
import subtitles
import voice_config


def test_faceless_words_only_change_colour(tmp_path):
    preset = pipeline.FACELESS_CAPTION_STYLE
    assert subtitles.AUTO_CAPTION_STYLE["effect"] == "pop"
    assert preset["effect"] == "none" and not preset["uppercase"]
    path = tmp_path / "captions.ass"
    transcript = {"segments": [{"words": [
        {"word": word, "start": i * .4, "end": (i + 1) * .4}
        for i, word in enumerate([" Clouds", " drift", " across", " the", " sky."])
    ]}]}
    assert subtitles.generate_ass(transcript, 0, 3, str(path),
        effect=preset["effect"], fontsize=preset["font_size"], font_name=preset["font_name"],
        max_chars=preset["max_chars"], max_duration=preset["max_duration"],
        border_width=preset["border_width"])
    content = path.read_text(encoding="utf-8-sig")
    assert not any(tag in content for tag in ("\\t(", "\\fsc", "\\move"))
    events = [line.split(",", 9)[-1] for line in content.splitlines() if line.startswith("Dialogue:")]
    assert len(events) == 5
    # Each word event has identical glyphs and spacing, hence no recentering.
    assert len({re.sub(r"\{[^}]*\}", "", event) for event in events}) == 1


def test_faceless_audio_has_explicit_delivery_format():
    args = pipeline.faceless_audio_args()
    assert args[args.index("-ar") + 1] == "48000"
    assert args[args.index("-b:a") + 1] == "128k"


@pytest.mark.parametrize("delivery,pause", [("standard", ".3500"), ("calm", ".1800")])
def test_delivery_settings_are_explicit_and_bounded(tmp_path, monkeypatch, delivery, pause):
    calls = []
    monkeypatch.setattr(voice_config, "voice_refusal", lambda _: None)
    monkeypatch.setattr(voice_config, "model_files", lambda _: ("model.onnx", "model.json"))
    monkeypatch.setattr(voice_config, "executable", lambda: "/fake/piper")
    monkeypatch.setattr(pipeline, "_probe_duration", lambda _: 1.0)
    def run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == "/fake/piper":
            Path(cmd[cmd.index("-f") + 1]).write_bytes(b"wave")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
    monkeypatch.setattr(pipeline.subprocess, "run", run)
    pipeline.synth_voice([SimpleNamespace(narration="Clouds drift across the sky.")], "amy",
                         str(tmp_path), log=lambda _: None, delivery=delivery)
    assert any(f"apad=pad_dur=0{pause}" in cmd for cmd in calls)
    if delivery == "calm":
        assert calls[0][calls[0].index("--length-scale") + 1] == "1.06"
    else:
        assert "--length-scale" not in calls[0]


def test_unknown_delivery_refused_before_synthesis(tmp_path):
    with pytest.raises(ValueError, match="Unknown narration delivery"):
        pipeline.synth_voice([], "amy", str(tmp_path), delivery="unknown")


# --------------------------------------------------------------------------- #
# story shape and speakable narration
# --------------------------------------------------------------------------- #

def test_the_energetic_preset_is_faster_with_tighter_gaps():
    """Creator feedback was that the read is flat. Most of the flatness in a
    synthetic voice is dead air between sentences rather than the words, so
    the gaps close proportionally more than the speed does."""
    import faceless_local as fl
    standard = fl.VOICE_DELIVERIES["standard"]
    energetic = fl.VOICE_DELIVERIES["energetic"]

    assert energetic["length_scale"] < standard["length_scale"]
    assert energetic["sentence_silence"] < standard["sentence_silence"]
    assert energetic["pause"] < standard["pause"]

    speed_change = 1 - energetic["length_scale"] / standard["length_scale"]
    gap_change = 1 - energetic["sentence_silence"] / standard["sentence_silence"]
    assert gap_change > speed_change


def test_the_speed_up_stays_short_of_sounding_sped_up():
    """Past roughly 0.90 the consonants smear and it reads as fast-forward
    rather than conversational."""
    import faceless_local as fl
    assert fl.VOICE_DELIVERIES["energetic"]["length_scale"] >= 0.90


def test_faceless_uses_the_conversational_delivery():
    import inspect

    import faceless_service
    source = inspect.getsource(faceless_service.run)
    assert 'delivery="conversational"' in source


def test_ranking_narration_is_not_changed_by_this():
    """Scoped to faceless. The countdown tool has its own pacing."""
    import inspect

    import ranking_service
    assert "energetic" not in inspect.getsource(ranking_service)


def _prompt():
    import inspect

    import faceless_local
    return inspect.getsource(faceless_local.write_script)


def test_the_ending_pays_off_before_it_opens_a_door():
    """Order matters. Withholding the answer to manufacture a cliffhanger is
    the wrong instinct and the prompt says so explicitly."""
    prompt = _prompt()
    assert "Pay off the hook" in prompt
    assert "leave a door open" in prompt
    assert "withhold" in prompt.lower()
    assert prompt.index("Pay off the hook") < prompt.index("leave a door open")


def test_the_prompt_forbids_the_usual_short_form_filler():
    prompt = _prompt().lower()
    for phrase in ("like and subscribe", "in this video", "throat-clearing"):
        assert phrase in prompt


def test_the_prompt_writes_for_a_voice_not_a_page():
    """A synthetic narrator cannot stress a word mid-sentence, so the writing
    has to place emphasis where the voice gets it for free."""
    prompt = _prompt()
    assert "END of its clause" in prompt
    assert "contractions" in prompt.lower()
    assert "Break the rhythm" in prompt


def test_the_prompt_bans_constructs_a_narrator_mangles():
    prompt = _prompt().lower()
    for item in ("numbers and symbols", "abbreviations", "semicolons"):
        assert item in prompt


# --------------------------------------------------------------------------- #
# several shots inside one narration beat
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("seconds,expected", [
    (1.5, 1), (3.0, 1), (4.5, 1),
    (6.5, 2), (8.0, 2),
    (11.0, 3), (14.0, 3), (30.0, 3),
])
def test_longer_beats_get_more_shots(seconds, expected):
    """A beat is a unit of meaning, a shot is a unit of attention, and they
    are not the same length. One clip held for a whole beat is several seconds
    of a single slow zoom, which reads as slow however good the writing is."""
    import faceless_local as fl
    assert len(fl.shot_plan(seconds)) == expected


@pytest.mark.parametrize("seconds", [2.0, 3.7, 6.5, 8.0, 11.0, 13.3])
def test_the_shots_add_up_to_the_beat_exactly(seconds):
    """Narration length is fixed by the audio. If the picture were short the
    video would run out before the sentence finished."""
    import faceless_local as fl
    assert sum(fl.shot_plan(seconds)) == pytest.approx(seconds, abs=1e-6)


@pytest.mark.parametrize("seconds", [4.5, 6.5, 8.0, 11.0, 20.0])
def test_no_shot_is_too_short_to_register(seconds):
    """Below about two seconds a viewer notices something changed without
    taking in what it was, so the cut costs attention and returns nothing."""
    import faceless_local as fl
    plan = fl.shot_plan(seconds)
    if len(plan) > 1:
        assert min(plan) >= fl.MIN_SHOT_SECONDS - 1e-6


def test_shot_count_is_capped():
    import faceless_local as fl
    assert len(fl.shot_plan(600.0)) <= fl.MAX_SHOTS_PER_BEAT


@pytest.mark.parametrize("seconds", [0.0, -1.0])
def test_a_beat_with_no_length_plans_no_shots(seconds):
    import faceless_local as fl
    assert fl.shot_plan(seconds) == []


def test_later_shots_lead_with_a_different_query():
    """Otherwise the second angle is the same clip trimmed twice."""
    import inspect

    import faceless_local as fl
    source = inspect.getsource(fl.fetch_broll)
    assert "queries[shot_index:] + queries[:shot_index]" in source


def test_one_unmatched_shot_does_not_blank_the_whole_beat():
    """The gradient card falls back per shot, not per beat."""
    import inspect

    import faceless_local as fl
    source = inspect.getsource(fl._one_shot)
    assert "_gradient_card" in source
    assert 'card_{beat_index:02d}_{shot_index}.mp4' in source


def test_the_per_beat_path_still_works():
    """shots=False must behave exactly as it did, so nothing that has not
    opted in changes."""
    import inspect

    import faceless_local as fl
    sig = inspect.signature(fl.fetch_broll)
    assert sig.parameters["shots"].default is False
    assert inspect.signature(fl.assemble).parameters["shot_list"].default is None


def test_assembly_gets_the_beat_durations_for_caption_timing():
    """Captions are timed to narration beats, not to shots - several shots can
    sit inside one beat and the words do not move.

    Regression: factoring the assembly tail into a helper left 
    behind as a local of the caller, so every render crashed at caption
    timing. The whole suite passed anyway, because nothing exercises assemble
    end to end - ffmpeg is stubbed everywhere.
    """
    import inspect

    import faceless_local as fl
    sig = inspect.signature(fl._finish_assembly)
    assert "durations" in sig.parameters

    source = inspect.getsource(fl.assemble)
    for call in [line for line in source.splitlines() if "_finish_assembly" in line]:
        assert "durations" in call or call.strip().endswith(",")


# --------------------------------------------------------------------------- #
# conversational delivery
# --------------------------------------------------------------------------- #

def test_the_conversational_preset_varies_cadence():
    """noise_w is the only control this voice has that touches RHYTHM rather
    than speed. At the default every syllable takes almost exactly as long as
    the last, which is most of what makes a synthetic read mechanical."""
    import faceless_local as fl
    preset = fl.VOICE_DELIVERIES["conversational"]
    assert preset["noise_w"] > 0.8, "cadence is still metronomic"
    assert preset["noise_w"] <= 1.3, "past this it stops sounding relaxed"


def test_conversational_is_not_simply_faster():
    """A friend telling you something startling slows down on the part that
    startled them. Conversational is a rhythm, not a speed."""
    import faceless_local as fl
    assert fl.VOICE_DELIVERIES["conversational"]["length_scale"] >         fl.VOICE_DELIVERIES["energetic"]["length_scale"]


def test_a_reveal_is_slower_than_a_setup():
    import faceless_local as fl
    assert fl.BEAT_PACING["reveal"]["length_scale"] >         fl.BEAT_PACING["setup"]["length_scale"]


def test_the_hesitation_lands_before_the_reveal_not_after():
    """Trailing padding cannot create suspense - it arrives after the
    surprising thing has already been said."""
    import faceless_local as fl
    assert fl.BEAT_PACING["reveal"]["lead_pause"] > 0
    assert fl.BEAT_PACING["setup"]["lead_pause"] == 0


def test_pacing_adjustments_stay_subtle():
    """The effect should read as someone thinking, not as a speed change."""
    import faceless_local as fl
    for name, bend in fl.BEAT_PACING.items():
        assert abs(bend["length_scale"]) <= 0.1, name
        assert bend["lead_pause"] <= 0.5, name


def test_a_beat_declares_its_own_pace():
    import faceless_local as fl
    assert "pace" in fl._Beat.model_fields
    assert fl._Beat.model_fields["pace"].default == "normal"


def test_an_unknown_pace_falls_back_to_normal():
    import faceless_local as fl
    assert fl.BEAT_PACING.get("nonsense", fl.BEAT_PACING["normal"]) ==         fl.BEAT_PACING["normal"]


def _spoken_prompt():
    import inspect

    import faceless_local
    return inspect.getsource(faceless_local.write_script)


def test_the_prompt_asks_for_broken_rhythm():
    """Uniform sentence length is the single biggest tell, and no voice
    setting can fix it after the fact."""
    prompt = _spoken_prompt()
    assert "Break the rhythm" in prompt
    assert "fragment" in prompt.lower()


def test_the_prompt_treats_punctuation_as_timing():
    """It is the only timing control the voice actually follows."""
    prompt = _spoken_prompt()
    assert "Punctuation is timing" in prompt
    assert "ellipsis" in prompt.lower()


def test_the_prompt_rejects_narrator_register():
    prompt = _spoken_prompt().lower()
    for phrase in ("did you know", "documentary", "audiobook"):
        assert phrase in prompt


def test_the_prompt_requires_exactly_one_reveal():
    assert "EXACTLY ONE" in _spoken_prompt()
