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
