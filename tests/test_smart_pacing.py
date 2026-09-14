"""Unit tests for smart_pacing.py."""

import os
import subprocess
import tempfile
import pytest

import smart_pacing


def test_invert_silence_empty():
    res = smart_pacing.invert_silence_to_speech([], 10.0)
    assert res == [(0.0, 10.0)]


def test_invert_silence_middle():
    # 2s speech, 3s silence (2-5), 5s speech (5-10)
    silence = [(2.0, 5.0)]
    speech = smart_pacing.invert_silence_to_speech(silence, 10.0)
    assert speech == [(0.0, 2.0), (5.0, 10.0)]


def test_invert_silence_start_and_end():
    silence = [(0.0, 1.0), (8.0, 10.0)]
    speech = smart_pacing.invert_silence_to_speech(silence, 10.0)
    assert speech == [(1.0, 8.0)]


def test_apply_margin_padding_expansion():
    speech = [(2.0, 4.0)]
    # lead_in=0.2, tail_out=0.3
    padded = smart_pacing.apply_margin_padding(speech, lead_in=0.2, tail_out=0.3, total_duration=10.0)
    assert len(padded) == 1
    assert abs(padded[0][0] - 1.8) < 1e-5
    assert abs(padded[0][1] - 4.3) < 1e-5


def test_apply_margin_padding_merges_overlaps():
    # Two speech segments close to each other
    speech = [(1.0, 2.0), (2.1, 3.5)]
    # With 0.15s lead_in and 0.2s tail_out, they will overlap:
    # 1.0 - 0.15 = 0.85; 2.0 + 0.20 = 2.20
    # 2.1 - 0.15 = 1.95; 3.5 + 0.20 = 3.70
    # Since 1.95 <= 2.20, they merge into (0.85, 3.70)
    padded = smart_pacing.apply_margin_padding(speech, lead_in=0.15, tail_out=0.20, total_duration=10.0)
    assert len(padded) == 1
    assert abs(padded[0][0] - 0.85) < 1e-5
    assert abs(padded[0][1] - 3.70) < 1e-5


def test_smart_pacing_on_real_audio_pipeline():
    """Generate a 4s test WAV (1s beep, 1.5s silence, 1.5s beep) and test detection."""
    with tempfile.TemporaryDirectory() as tmpdir:
        test_wav = os.path.join(tmpdir, "test_pacing.wav")
        tight_wav = os.path.join(tmpdir, "test_tight.wav")

        # 1s 440Hz sine + 1.5s silence + 1.5s 440Hz sine
        filter_str = "sine=f=440:d=1.0[a1];aevalsrc=0:d=1.5[a2];sine=f=440:d=1.5[a3];[a1][a2][a3]concat=n=3:v=0:a=1[out]"
        cmd = [
            "ffmpeg", "-y", "-f", "lavfi", "-i", filter_str,
            "-c:a", "pcm_s16le", test_wav
        ]
        res = subprocess.run(cmd, capture_output=True)
        assert res.returncode == 0
        assert os.path.exists(test_wav)

        plan = smart_pacing.tighten_audio_file(test_wav, tight_wav, min_silence_duration=0.5, lead_in=0.1, tail_out=0.1)
        assert plan["needs_tightening"] is True
        assert plan["applied"] is True
        assert os.path.exists(tight_wav)

        new_dur = smart_pacing.get_media_duration(tight_wav)
        orig_dur = smart_pacing.get_media_duration(test_wav)
        assert new_dur < orig_dur
        # Original was 4.0s; roughly ~1.3s of dead silence removed
        assert plan["savings_seconds"] > 0.8
