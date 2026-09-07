"""Voice policy, executable boundary and private-test behaviour."""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import voice_config as vc


@pytest.fixture
def installed(tmp_path, monkeypatch):
    monkeypatch.setenv("PIPER_ENABLED", "true")
    monkeypatch.setenv("APP_ENV", "private_preview")
    monkeypatch.setenv("PIPER_VOICES_DIR", str(tmp_path))
    monkeypatch.setattr(vc, "executable", lambda: "/fake/piper")
    for path in vc.model_files("amy"):
        Path(path).write_bytes(b"fixture")
    return tmp_path


def test_switch_defaults_off():
    assert not vc.piper_enabled()
    assert not vc.voice_available("amy")


def test_private_installed_voice_can_run_but_is_not_cleared(installed):
    assert vc.voice_available("amy")
    assert vc.describe("amy")["commercialStatus"] == "unverified"
    assert vc.describe("amy")["label"] == "Amy · Private test voice"


@pytest.mark.parametrize("missing_index", [0, 1])
def test_missing_pair_member_refuses_without_leaking_paths(installed, missing_index):
    Path(vc.model_files("amy")[missing_index]).unlink()
    refusal = vc.voice_refusal("amy")
    assert "not installed" in refusal and str(installed) not in refusal


def test_missing_engine_refuses(installed, monkeypatch):
    monkeypatch.setattr(vc, "executable", lambda: None)
    assert "engine is not installed" in vc.voice_refusal("amy")


def test_unknown_voice_never_silently_falls_back(installed):
    assert vc.voice_refusal("../../arbitrary")


def test_runtime_default_is_not_frozen_at_import(installed, monkeypatch):
    monkeypatch.setenv("PIPER_DEFAULT_VOICE", "amy")
    assert vc.default_voice() == "amy"


def test_unrecognised_environment_is_closed(installed, monkeypatch):
    monkeypatch.setenv("APP_ENV", "staging")
    assert vc.voice_refusal("amy")


def test_production_refuses_at_runtime_and_startup(installed, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    assert "production" in vc.voice_refusal("amy")
    with pytest.raises(RuntimeError, match="Refusing to start"):
        vc.assert_startup_safe()


def test_production_enabled_voice_stops_api_and_worker_before_work(installed, monkeypatch):
    import asyncio
    import app
    import worker
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(RuntimeError, match="Refusing to start"):
        worker.run_forever(once=True)

    async def start():
        async with app.lifespan(app.app):
            pytest.fail("unsafe app booted")
    with pytest.raises(RuntimeError, match="Refusing to start"):
        asyncio.run(start())


def test_explicit_clearance_not_implied_by_environment(installed, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("VOICE_COMMERCIAL_CLEARANCE", "false")
    assert vc.voice_refusal("amy")
    monkeypatch.setenv("VOICE_COMMERCIAL_CLEARANCE", "true")
    assert vc.voice_available("amy")  # test-only; no deployment setting is changed


def test_engine_is_only_invoked_as_a_bounded_cli(installed, monkeypatch):
    import faceless_local as pipeline
    import subprocess
    calls = []
    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        if cmd[0] == "/fake/piper":
            Path(cmd[cmd.index("-f") + 1]).write_bytes(b"wav")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    monkeypatch.setattr(pipeline, "_probe_duration", lambda _: 1.0)
    pipeline.synth_voice([SimpleNamespace(narration="A private voice test.")], "amy", str(installed),
                         log=lambda _: None, minimum_durations=[5.0])
    cmd, args = calls[0]
    assert cmd[0] == "/fake/piper" and cmd[cmd.index("-m") + 1] == vc.model_files("amy")[0]
    assert cmd[cmd.index("--config") + 1] == vc.model_files("amy")[1]
    assert args["timeout"] == 180 and not args.get("shell", False)
    assert any("apad=pad_dur=4.0000" in command for command, _ in calls)


def test_ranking_validation_rejects_narration(installed, monkeypatch):
    import ranking_service
    monkeypatch.setenv("LLM_API_KEY", "configured")
    with pytest.raises(ranking_service.RankingError, match="Narration is disabled"):
        ranking_service.validate_request(
            urls=["https://youtu.be/dQw4w9WgXcQ", "https://youtu.be/jNQXAC9IVRw"],
            criterion="most surprising", narrate=True, voice="amy")


def test_model_paths_are_not_public():
    from starlette.testclient import TestClient
    import app
    client = TestClient(app.app)
    for prefix in ("/assets/piper_voices/", "/videos/", "/static/piper_voices/"):
        result = client.get(prefix + "en_US-amy-medium.onnx")
        assert result.status_code in (401, 404)
