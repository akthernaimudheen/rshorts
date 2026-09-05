"""Real media checks for source-audio retention and narration slot alignment."""
import json
import os
import subprocess
from pathlib import Path

import pytest
import ranking


def probe(path):
    return json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]))


def test_countdown_without_narration_keeps_source_audio(tmp_path, monkeypatch):
    # Deterministic synthetic inputs, no YouTube, script provider or voice key.
    monkeypatch.setattr(ranking, "W", 180)
    monkeypatch.setattr(ranking, "H", 320)
    monkeypatch.setattr(ranking, "video_encode_args", lambda _: ["-c:v", "libx264", "-preset", "ultrafast"])
    source = tmp_path / "test-source.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=blue:s=180x320:r=30",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "2",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(source)], check=True)
    monkeypatch.setattr(ranking, "_download", lambda *args: str(source))
    monkeypatch.setattr(ranking.transcribe_backends, "transcribe_media", lambda _: {"text": "test"})
    result = ranking._RankResult(title="Audio test", intro="Test intro", outro="Test outro", ranking=[
        ranking._Ranked(source_index=i, label=f"Test {i}", one_liner="Test", best_start=0, best_end=2)
        for i in range(2)])
    monkeypatch.setattr(ranking, "rank_sources", lambda *args: result)
    out = ranking.generate_ranking_short(["test-a", "test-b"], "test", str(tmp_path), music=False, narrate=False, log=lambda _: None)
    streams = probe(out["video_path"])["streams"]
    assert any(stream["codec_type"] == "audio" for stream in streams)
    # The reference style starts directly on ranked footage (no intro card).
    samples = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", "0.5", "-i", out["video_path"],
                                       "-t", "1", "-f", "s16le", "-ac", "1", "-"])
    import array
    pcm = array.array('h', samples)
    assert pcm and max(abs(value) for value in pcm) > 100


def test_narration_controls_each_video_slot(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(ranking, "_download", lambda *args: "fake.mp4")
    monkeypatch.setattr(ranking, "_probe_dur", lambda _: 25)
    monkeypatch.setattr(ranking.transcribe_backends, "transcribe_media", lambda _: {})
    monkeypatch.setattr(ranking, "_cut_and_frame", lambda *args, **kwargs: 8)
    model = ranking._RankResult(title="Slots", intro="intro", outro="outro", ranking=[
        ranking._Ranked(source_index=i, label="test", one_liner="line", best_start=0, best_end=8)
        for i in range(2)])
    monkeypatch.setattr(ranking, "rank_sources", lambda *args: model)
    def voice(*args, minimum_durations, **kwargs):
        assert minimum_durations == [8, 8]
        return "voice.wav", [9, 8]
    monkeypatch.setattr(ranking._fl, "synth_voice", voice)
    monkeypatch.setattr(ranking._subs, "generate_ass", lambda *args, **kwargs: False)
    monkeypatch.setattr(ranking.os, "replace", lambda *args: None)
    monkeypatch.setattr(ranking.subprocess, "run", lambda cmd, **kwargs: calls.append(cmd))
    ranking.generate_ranking_short(["test-a", "test-b"], "test", str(tmp_path), music=False, narrate=True, log=lambda _: None)
    pads = [cmd for cmd in calls if str(cmd[-1]).endswith("_pad.mp4")]
    assert [float(cmd[cmd.index("-t") + 1]) for cmd in pads] == [9]


def test_mobile_ranking_overlay_is_persistent_and_compact():
    graph = ranking.ranking_overlay(
        "Ranking funny cat moments",
        [(3, "Sleepy cat"), (2, "White cat"), (1, "Fast cat")],
        active_rank=2)
    assert "RANKING FUNNY CAT MOMENTS" in graph
    assert all(f"text='{rank}.'" in graph for rank in (3, 2, 1))
    assert "fontsize=170" not in graph
    assert graph.count("drawbox=") == 3  # title, accent and active-row plate


def test_countdown_order_is_worst_to_best(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(ranking, "_download", lambda *args: "fake.mp4")
    monkeypatch.setattr(ranking, "_probe_dur", lambda _: 20)
    monkeypatch.setattr(ranking.transcribe_backends, "transcribe_media", lambda _: {})
    result = ranking._RankResult(
        title="Order", intro="unused", outro="unused", ranking=[
            ranking._Ranked(source_index=0, label="Worst", one_liner="A",
                            best_start=0, best_end=8),
            ranking._Ranked(source_index=1, label="Best", one_liner="B",
                            best_start=0, best_end=8),
        ])
    monkeypatch.setattr(ranking, "rank_sources", lambda *args: result)
    def cut(src, start, end, rank, label, out, **kwargs):
        calls.append((rank, label))
        return 8
    monkeypatch.setattr(ranking, "_cut_and_frame", cut)
    monkeypatch.setattr(ranking.subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(ranking.shutil, "copyfile", lambda *args: None)
    monkeypatch.setattr(ranking.os, "replace", lambda *args: None)
    ranking.generate_ranking_short(
        ["a", "b"], "best", str(tmp_path), narrate=False, music=False,
        log=lambda _: None)
    assert calls == [(2, "Worst"), (1, "Best")]
