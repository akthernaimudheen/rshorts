"""Offline provider contract, concurrency, spending and fallback tests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import urllib.error
import urllib.parse
import wave

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import db
import entitlements
import faceless_local
import jobqueue
import narration_provider as tts
import usage_ledger as ledger


def wav(path):
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(b"\0\0" * 2400)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path / "private"))
    monkeypatch.setenv("DEEPGRAM_API_KEY", "offline-test-placeholder")
    monkeypatch.setenv("VOICE_PROVIDER", "auto")
    engine = create_engine(f"sqlite:///{tmp_path / 'usage.sqlite'}",
                          connect_args={"check_same_thread": False, "timeout": 20})
    db.Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    contexts = []
    with maker() as session:
        for n in range(2):
            user = db.User(email=f"tts{n}@example.test", email_normalised=f"tts{n}@example.test",
                           password_hash="test", status=db.UserStatus.active)
            session.add(user)
            session.flush()
            entitlements.grant_credits(session, user_id=user.id, credits=20, reason="beta")
            job = db.Job(user_id=user.id, kind=db.JobKind.faceless, status=db.JobStatus.running)
            session.add(job)
            session.flush()
            entitlements.reserve(session, user_id=user.id, job_id=job.id, credits=3)
            contexts.append(tts.Context(user.id, job.id, maker))
        session.commit()
    calls = []
    def request(text, model, speed, destination):
        calls.append((text, model, speed))
        wav(destination)
        return ledger.ProviderReceipt(len(text), None, 0, provider_request_id="test-request")
    monkeypatch.setattr(tts, "_request", request)
    yield contexts, calls, tmp_path
    engine.dispose()


def test_success_cache_and_no_extra_wallet_charge(setup):
    contexts, calls, root = setup
    context = contexts[0]
    result = tts.generate("Hello world", root / "one.wav", context)
    import deepgram_voices
    # Asserted against the configured default rather than a literal, so
    # moving the default voice is a product decision and not a test edit.
    expected = deepgram_voices.model_for(deepgram_voices.default_voice())
    assert result == {"provider": "deepgram", "model": expected, "cached": False}
    assert tts.generate("Hello world", root / "two.wav", context)["cached"]
    assert len(calls) == 1
    with context.session_factory() as session:
        op = session.scalar(select(db.UsageOperation).where(db.UsageOperation.provider == "deepgram"))
        assert op.actual_usage == 11 and op.provider_cost_micros is None
        assert op.reservation_id is None and op.credits_reserved == 0
        assert entitlements.balance(session, context.user_id) == 17
        assert jobqueue.succeed(session, job_id=context.project_id)
        session.refresh(op)
        assert op.status == "succeeded" and op.credits_consumed == 0
        assert entitlements.balance(session, context.user_id) == 17


@pytest.mark.parametrize("variable,value", [
    ("DEEPGRAM_API_KEY", ""), ("VOICE_PROVIDER", "piper"), ("DEEPGRAM_ENABLED", "false"),
    ("DEEPGRAM_MAX_CHARS_TOTAL", "0"), ("DEEPGRAM_TTS_MODEL", "bad-model"),
    ("DEEPGRAM_TTS_SPEED", "nan"), ("DEEPGRAM_DISABLE_AFTER", "2000-01-01T00:00:00Z"),
])
def test_disabled_configuration_never_dispatches(setup, monkeypatch, variable, value):
    contexts, calls, root = setup
    monkeypatch.setenv(variable, value)
    with pytest.raises(tts.NarrationUnavailable):
        tts.generate("Hello", root / "out.wav", contexts[0])
    assert calls == []


@pytest.mark.parametrize("variable", ["DEEPGRAM_MAX_CHARS_TOTAL", "DEEPGRAM_MAX_CHARS_DAILY",
    "DEEPGRAM_MAX_CHARS_USER_DAILY", "DEEPGRAM_MAX_CHARS_REQUEST", "DEEPGRAM_MAX_COST_MICROS"])
def test_budget_or_character_limit_prevents_dispatch(setup, monkeypatch, variable):
    contexts, calls, root = setup
    monkeypatch.setenv(variable, "1")
    with pytest.raises(tts.NarrationUnavailable):
        tts.generate("Hello", root / "out.wav", contexts[0])
    assert calls == []


@pytest.mark.parametrize("error", [TimeoutError("private response"),
    urllib.error.HTTPError("https://api.example/?secret=private", 429, "private", {}, None)])
def test_failure_keeps_uncertain_budget_and_hides_response(setup, monkeypatch, error):
    contexts, calls, root = setup
    context = contexts[0]
    def fail(*_a):
        raise error
    monkeypatch.setattr(tts, "_request", fail)
    with pytest.raises(tts.NarrationUnavailable) as caught:
        tts.generate("Hello", root / "out.wav", context)
    assert str(caught.value) == "provider_unavailable"
    with context.session_factory() as session:
        assert tts.budget_usage(session) == (5, 300)
        row = session.scalar(select(db.UsageOperation).where(db.UsageOperation.provider == "deepgram"))
        assert row.provider_cost_micros is None and row.credits_consumed == 0
        assert row.status in {"failed", "unknown"}
        assert "private" not in (row.error_code or "")
        if isinstance(error, urllib.error.HTTPError):
            assert session.get(db.ProviderBudget, "deepgram").blocked_until
    with pytest.raises(tts.NarrationUnavailable):
        tts.generate("Hello", root / "again.wav", context)


def test_two_users_cannot_race_global_budget(setup, monkeypatch):
    contexts, calls, root = setup
    monkeypatch.setenv("DEEPGRAM_MAX_CHARS_TOTAL", "5")
    def attempt(index):
        try:
            tts.generate("Hello", root / f"{index}.wav", contexts[index])
            return True
        except tts.NarrationUnavailable:
            return False
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(attempt, [0, 1])) == 1
    assert len(calls) == 1


def test_simultaneous_same_audio_is_requested_once(setup):
    contexts, calls, root = setup
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda n: tts.generate("Hello", root / f"{n}.wav", contexts[0]), [0, 1]))
    assert len(calls) == 1


def test_cache_is_per_user_and_voice_speed(setup, monkeypatch):
    contexts, calls, root = setup
    for context in contexts:
        tts.generate("Hello", root / "out.wav", context)
    monkeypatch.setenv("DEEPGRAM_TTS_SPEED", "1.2")
    tts.generate("Hello", root / "out.wav", contexts[0])
    monkeypatch.setenv("DEEPGRAM_TTS_MODEL", "aura-2-asteria-en")
    tts.generate("Hello", root / "out.wav", contexts[0])
    assert len(calls) == 4


def test_provider_success_then_project_failure_refunds_base_only(setup):
    contexts, calls, root = setup
    context = contexts[0]
    tts.generate("Hello", root / "out.wav", context)
    with context.session_factory() as session:
        jobqueue.fail(session, job_id=context.project_id, retryable=False)
        assert entitlements.balance(session, context.user_id) == 20
        row = session.scalar(select(db.UsageOperation).where(db.UsageOperation.provider == "deepgram"))
        assert row.status == "failed" and row.actual_usage == 5
        assert tts.budget_usage(session)[0] == 5


def test_invalid_audio_is_not_cached(setup, monkeypatch):
    contexts, calls, root = setup
    def broken(text, model, speed, destination):
        destination.write_bytes(b"invalid")
        return ledger.ProviderReceipt(5, 150, 0)
    monkeypatch.setattr(tts, "_request", broken)
    with pytest.raises(tts.NarrationUnavailable):
        tts.generate("Hello", root / "out.wav", contexts[0])
    assert not list(tts.cache_root().glob("*/*.wav"))


def test_retention_is_scoped_to_owner(setup):
    contexts, calls, root = setup
    for context in contexts:
        tts.generate("Hello", root / "out.wav", context)
    assert tts.cleanup_cache(user_id=contexts[0].user_id) == 1
    assert len(list(tts.cache_root().glob("*/*.wav"))) == 1


def test_http_request_contract_and_receipt(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "offline-placeholder")
    monkeypatch.setenv("DEEPGRAM_COST_MICROS_PER_CHAR", "30")
    source = tmp_path / "source.wav"
    wav(source)
    class Response(io.BytesIO):
        headers = {"dg-char-count": "5", "dg-request-id": "req-1"}
    def open_request(request, timeout):
        parsed = urllib.parse.urlparse(request.full_url)
        assert parsed.netloc == "api.deepgram.com" and parsed.path == "/v1/speak"
        params = urllib.parse.parse_qs(parsed.query)
        assert params["model"] == ["aura-2-thalia-en"]
        assert params["mip_opt_out"] == ["true"]
        assert params["container"] == ["wav"] and params["sample_rate"] == ["24000"]
        assert request.get_header("Authorization") == "Token offline-placeholder"
        assert json.loads(request.data) == {"text": "Hello"}
        assert timeout <= 60
        return Response(source.read_bytes())
    monkeypatch.setattr(tts.urllib.request, "build_opener", lambda *_a: SimpleNamespace(open=open_request))
    result = tts._request("Hello", "aura-2-thalia-en", 1.0, tmp_path / "out.wav")
    assert result.actual_usage == 5 and result.provider_cost_micros == 150
    assert result.provider_request_id == "req-1"
    monkeypatch.setenv("DEEPGRAM_MAX_AUDIO_BYTES", "10")
    with pytest.raises(tts.NarrationUnavailable):
        tts._request("Hello", "aura-2-thalia-en", 1.0, tmp_path / "large.wav")
    assert tts._NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.example") is None


@pytest.mark.parametrize("deepgram_ok", [True, False])
def test_synthesis_real_ffmpeg_with_mock_tts_and_piper(setup, monkeypatch, deepgram_ok):
    contexts, calls, root = setup
    import voice_config
    monkeypatch.setattr(voice_config, "voice_refusal", lambda _: None)
    monkeypatch.setattr(voice_config, "model_files", lambda _: ("model", "config"))
    monkeypatch.setattr(voice_config, "executable", lambda: "mock-piper")
    original_run = faceless_local.subprocess.run
    local_calls = []
    def run(command, **kwargs):
        if command[0] == "mock-piper":
            local_calls.append(1)
            wav(command[command.index("-f") + 1])
            return SimpleNamespace(returncode=0)
        return original_run(command, **kwargs)
    monkeypatch.setattr(faceless_local.subprocess, "run", run)
    if not deepgram_ok:
        monkeypatch.setenv("DEEPGRAM_MAX_CHARS_DAILY", "1")
    metadata = []
    path, durations = faceless_local.synth_voice(
        [faceless_local._Beat(narration="Hello", visual_query="ocean")], "amy", str(root),
        narration_context=contexts[0], narration_metadata=metadata, log=lambda _: None)
    assert Path(path).stat().st_size > 44 and durations[0] > 0
    assert metadata[0]["provider"] == ("deepgram" if deepgram_ok else "piper")
    assert len(local_calls) == (0 if deepgram_ok else 1)


def test_piper_commercial_gate_is_not_bypassed_on_fallback(setup, monkeypatch):
    import voice_config
    contexts, calls, root = setup
    monkeypatch.setenv("DEEPGRAM_MAX_CHARS_DAILY", "1")
    monkeypatch.setattr(voice_config, "voice_refusal", lambda _: "Commercial voice not cleared")
    with pytest.raises(RuntimeError, match="Commercial voice not cleared"):
        faceless_local.synth_voice([faceless_local._Beat(narration="Hello", visual_query="ocean")],
            "amy", str(root), narration_context=contexts[0], log=lambda _: None)
    assert calls == []
