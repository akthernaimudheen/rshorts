"""Worker correctness: claiming, leases, settlement, recovery, cleanup.

FIRST-PARTY TEST. Also replaces tests/test_deploy_drain.py: draining the API is
no longer the operation that matters, because the API does not process video.
Draining the worker is.
"""

import json
import os
import subprocess
import sys
from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import db as dbmod
import entitlements as ent
import jobqueue as q
try:
    import main
except ModuleNotFoundError as _main_missing:
    # main.py imports torch/scenedetect/mediapipe/yt_dlp unconditionally.
    # CI deliberately installs no heavy ML stack (gated-off paths only);
    # these tests still run in ML-equipped environments.
    pytest.skip(
        f"main.py requires the heavy ML stack ({_main_missing.name})",
        allow_module_level=True)
import source_urls
import storage
import worker


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'w.sqlite3'}",
                           future=True,
                           connect_args={"check_same_thread": False})
    dbmod.Base.metadata.create_all(engine)
    storage.reset_backend_for_tests(
        storage.LocalFilesystemBackend(root=str(tmp_path / "store")))
    s = sessionmaker(bind=engine, expire_on_commit=False, future=True)()
    try:
        yield s
    finally:
        s.close()
        storage.reset_backend_for_tests(None)


@pytest.fixture()
def user(session):
    u = dbmod.User(email="w@example.com", email_normalised="w@example.com",
                   password_hash="x", status=dbmod.UserStatus.active)
    session.add(u)
    session.commit()
    ent.grant_credits(session, user_id=u.id, credits=100, reason="test")
    session.commit()
    return u


def _upload(session, user, size=200_000):
    key = storage.new_storage_key()
    storage.backend().write_stream(key, [b"\x00" * size], "video/mp4")
    a = dbmod.Asset(user_id=user.id, kind=dbmod.AssetKind.upload,
                    storage_key=key, display_name="in.mp4",
                    content_type="video/mp4", size_bytes=size,
                    completed_at=dbmod.utcnow())
    session.add(a)
    session.commit()
    return a


def _job(session, user, *, credits=5, max_attempts=3):
    upload = _upload(session, user)
    job, _ = q.enqueue(session, user_id=user.id, source_asset_id=upload.id,
                       max_attempts=max_attempts)
    ent.reserve(session, user_id=user.id, job_id=job.id, credits=credits)
    session.commit()
    return job


def _youtube_job(session, user, *, credits=1):
    source = dbmod.Asset(
        user_id=user.id, kind=dbmod.AssetKind.upload,
        storage_key=f"remote-{storage.new_storage_key()}",
        display_name="YouTube dQw4w9WgXcQ",
        content_type="video/x-youtube-url", size_bytes=0,
        completed_at=dbmod.utcnow(),
        meta={"sourceType": "youtube", "sourceUrl":
              "https://www.youtube.com/watch?v=dQw4w9WgXcQ"})
    session.add(source)
    session.flush()
    job, _ = q.enqueue(session, user_id=user.id, source_asset_id=source.id)
    ent.reserve(session, user_id=user.id, job_id=job.id, credits=credits)
    session.commit()
    q.claim(session, worker="youtube-worker")
    return session.get(dbmod.Job, job.id), source


def _fake_render(tmp_path, name="subtitled_clip_1.mp4", size=200_000):
    p = tmp_path / name
    p.write_bytes(b"\x00" * size)
    return str(p)


# --------------------------------------------------------------------------- #
# 2 + 3. claiming and leases
# --------------------------------------------------------------------------- #

def test_a_queued_job_is_claimed_only_once(session, user):
    _job(session, user)
    assert q.claim(session, worker="w1") is not None
    assert q.claim(session, worker="w2") is None


def test_two_workers_cannot_hold_the_same_active_lease(session, user):
    """The second worker must not get the job while the first is heartbeating."""
    job = _job(session, user)
    first = q.claim(session, worker="w1")
    q.heartbeat(session, job_id=job.id)
    assert q.claim(session, worker="w2") is None
    assert session.get(dbmod.Job, job.id).claimed_by == "w1"
    assert first.id == job.id


def test_lease_expiry_lets_another_worker_take_over(session, user):
    """Requirement 9: a crashed worker's job is reclaimed."""
    job = _job(session, user)
    q.claim(session, worker="dead")
    job.heartbeat_at = dbmod.utcnow() - q.STALE_AFTER - timedelta(minutes=1)
    session.commit()

    q.reconcile_stale(session)
    taken = q.claim(session, worker="alive")
    assert taken is not None and taken.claimed_by == "alive"


# --------------------------------------------------------------------------- #
# 4. durable, monotonic progress
# --------------------------------------------------------------------------- #

def test_progress_is_persisted_and_monotonic(session, user):
    job = _job(session, user)
    q.claim(session, worker="w1")

    for stage in ["validating", "probing", "transcribing", "reframing"]:
        worker.set_stage(session, job.id, stage)
    assert session.get(dbmod.Job, job.id).progress == \
        worker.STAGE_PROGRESS["reframing"]
    # Re-entering an earlier stage (a retry) must not walk the bar backwards.
    worker.set_stage(session, job.id, "validating")
    assert session.get(dbmod.Job, job.id).progress == \
        worker.STAGE_PROGRESS["reframing"]
    assert session.get(dbmod.Job, job.id).stage == "validating"


def test_opaque_clip_pipeline_pulses_without_claiming_a_later_stage(
        session, user, monkeypatch):
    job = _job(session, user)
    q.claim(session, worker="w1")
    worker.set_stage(session, job.id, "selecting")
    monkeypatch.setattr(worker.time, "monotonic", lambda: 450.0)
    worker.pulse_long_pipeline(session, job.id, started=0.0)
    current = session.get(dbmod.Job, job.id)
    assert current.stage == "selecting"
    assert 45 < current.progress < worker.STAGE_PROGRESS["reframing"]

def test_every_declared_stage_has_progress(session):
    for name, _ in worker.STAGES:
        assert name in worker.STAGE_PROGRESS


def test_youtube_metadata_sets_duration_and_resizes_credit_hold(
        session, user, tmp_path, monkeypatch):
    job, source = _youtube_job(session, user)
    seen = {}

    def metadata_command(_db, **kwargs):
        seen["cmd"] = kwargs["cmd"]
        probe_template = kwargs["cmd"][kwargs["cmd"].index("-o") + 1]
        probe_path = probe_template.replace("%(ext)s", "mp4")
        os.makedirs(os.path.dirname(probe_path), exist_ok=True)
        with open(probe_path, "wb") as handle:
            handle.write(b"probe")
        return subprocess.CompletedProcess(
            kwargs["cmd"], 0,
            stdout=json.dumps({"duration": 125, "title": "A safe title",
                               "is_live": False}), stderr="")

    monkeypatch.setattr(worker, "run_command_with_heartbeat", metadata_command)
    worker._youtube_metadata(
        session, job, source,
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ", str(tmp_path))

    session.refresh(source)
    reservation = session.query(dbmod.CreditReservation).filter_by(
        job_id=job.id).one()
    assert source.duration_seconds == 125
    assert source.display_name == "A safe title"
    assert reservation.credits == 3
    extractor_index = seen["cmd"].index("--extractor-args")
    # Assert the shared source, not a literal: the working client set
    # rotates, so pinning a string here would make a correct config change
    # look like a regression. What matters is that the access probe and the
    # download stage read the same list.
    assert seen["cmd"][extractor_index + 1] == \
        source_urls.youtube_player_client_arg()
    assert source_urls.youtube_player_clients() == \
        main._youtube_player_clients()
    assert "--test" in seen["cmd"]
    assert "--no-simulate" in seen["cmd"]
    assert not os.path.exists(tmp_path / ".youtube-access-check")
    assert seen["cmd"][-1] == \
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_youtube_pipeline_uses_the_canonical_url_not_a_local_path(
        session, user, tmp_path, monkeypatch):
    job, source = _youtube_job(session, user)
    seen = {}
    monkeypatch.setenv("LLM_API_KEY", "configured-for-test")
    monkeypatch.setattr(worker, "_youtube_metadata",
                        lambda *_args, **_kwargs: {"duration": 30})
    monkeypatch.setattr(worker, "probe_duration", lambda _path: 12.0)

    def pipeline_command(_db, **kwargs):
        seen["cmd"] = kwargs["cmd"]
        _fake_render(tmp_path)
        return subprocess.CompletedProcess(kwargs["cmd"], 0, stdout="", stderr="")

    monkeypatch.setattr(worker, "run_command_with_heartbeat", pipeline_command)
    clips = worker.run_pipeline(session, job, str(tmp_path))

    assert len(clips) == 1
    assert "-i" not in seen["cmd"]
    url_index = seen["cmd"].index("-u", 3)
    assert seen["cmd"][url_index + 1] == source.meta["sourceUrl"]


# --------------------------------------------------------------------------- #
# 5 + 8. artifacts and settlement on success
# --------------------------------------------------------------------------- #

def test_success_creates_private_artifacts_and_commits_credits_once(
        session, user, tmp_path):
    job = _job(session, user, credits=5)
    q.claim(session, worker="w1")

    worker.attach_clip(session, job=job, index=0,
                       source_path=_fake_render(tmp_path),
                       display_name="clip1.mp4", duration=12.0)
    q.succeed(session, job_id=job.id)
    ent.commit_for_job(session, job_id=job.id)
    ent.commit_for_job(session, job_id=job.id)         # replay
    session.commit()

    clips = session.query(dbmod.Asset).filter_by(
        kind=dbmod.AssetKind.clip).all()
    assert len(clips) == 1
    assert clips[0].user_id == user.id
    assert storage.backend().exists(clips[0].storage_key)
    assert session.query(dbmod.UsageEvent).count() == 1
    assert ent.balance(session, user.id) == 95


def test_retry_does_not_duplicate_artifacts(session, user, tmp_path):
    """Requirement 8: a crashed attempt must not leave a second copy."""
    job = _job(session, user)
    for _ in range(3):
        worker.attach_clip(session, job=job, index=0,
                           source_path=_fake_render(tmp_path),
                           display_name="clip1.mp4", duration=12.0)
    assert session.query(dbmod.Asset).filter_by(
        kind=dbmod.AssetKind.clip).count() == 1


def test_artifact_key_is_deterministic_per_job_and_index():
    a = worker.artifact_key("11111111-2222-3333-4444-555555555555", 0)
    b = worker.artifact_key("11111111-2222-3333-4444-555555555555", 0)
    c = worker.artifact_key("11111111-2222-3333-4444-555555555555", 1)
    assert a == b and a != c


# --------------------------------------------------------------------------- #
# 6 + 7. settlement on failure and cancellation
# --------------------------------------------------------------------------- #

def test_terminal_failure_releases_credits_once(session, user):
    job = _job(session, user, credits=5, max_attempts=1)
    q.claim(session, worker="w1")
    assert ent.balance(session, user.id) == 95

    worker._fail(session, job, "moov atom not found", retryable=False)
    worker._fail(session, job, "moov atom not found", retryable=False)  # replay

    assert ent.balance(session, user.id) == 100
    assert session.query(dbmod.UsageEvent).count() == 0


def test_retryable_failure_keeps_the_hold(session, user):
    """A requeued job must keep its reservation, or the retry runs unpaid."""
    job = _job(session, user, credits=5, max_attempts=3)
    q.claim(session, worker="w1")
    worker._fail(session, job, "HTTP Error 503", retryable=True)

    assert session.get(dbmod.Job, job.id).status is dbmod.JobStatus.queued
    assert ent.balance(session, user.id) == 95, "hold must survive a requeue"


def test_cancellation_releases_credits_once(session, user):
    job = _job(session, user, credits=5)
    q.claim(session, worker="w1")
    q.request_cancel(session, job_id=job.id, user_id=user.id)

    q.mark_cancelled(session, job_id=job.id)
    ent.release_for_job(session, job_id=job.id)
    ent.release_for_job(session, job_id=job.id)        # replay
    session.commit()

    assert session.get(dbmod.Job, job.id).status is dbmod.JobStatus.cancelled
    assert ent.balance(session, user.id) == 100


def test_cancellation_is_detected_between_stages(session, user):
    job = _job(session, user)
    q.claim(session, worker="w1")
    q.request_cancel(session, job_id=job.id, user_id=user.id)
    with pytest.raises(worker.Cancelled):
        worker.check_cancelled(session, job.id)


# --------------------------------------------------------------------------- #
# 10 + 11. repeatedly stale becomes terminal, and releases credits
# --------------------------------------------------------------------------- #

def test_repeatedly_stale_job_becomes_terminally_failed(session, user):
    job = _job(session, user, credits=5, max_attempts=1)
    q.claim(session, worker="dead")
    job.heartbeat_at = dbmod.utcnow() - q.STALE_AFTER - timedelta(minutes=1)
    session.commit()

    out = q.reconcile_stale(session)
    assert out["failed"] == 1
    row = session.get(dbmod.Job, job.id)
    assert row.status is dbmod.JobStatus.failed
    assert row.error_code == "worker_lost"


def test_terminal_stale_failure_releases_credits(session, user):
    """Requirement 11 - the customer must not pay for a worker that died."""
    job = _job(session, user, credits=5, max_attempts=1)
    q.claim(session, worker="dead")
    job.heartbeat_at = dbmod.utcnow() - q.STALE_AFTER - timedelta(minutes=1)
    session.commit()

    q.reconcile_stale(session)
    ent.release_for_job(session, job_id=job.id)
    session.commit()
    assert ent.balance(session, user.id) == 100


# --------------------------------------------------------------------------- #
# 12. temporary files
# --------------------------------------------------------------------------- #

def test_temp_directory_is_removed_after_failure(session, user, monkeypatch):
    job = _job(session, user, max_attempts=1)
    q.claim(session, worker="w1")
    seen = {}

    def boom(db, j, workdir, on_stage=None):
        seen["dir"] = workdir
        assert os.path.isdir(workdir)
        raise RuntimeError("kaboom")

    monkeypatch.setattr(worker, "run_pipeline", boom)
    worker.process_job(session, job)
    assert not os.path.exists(seen["dir"]), "temp tree must not survive a failure"


def test_temp_directory_is_removed_after_success(session, user, monkeypatch,
                                                 tmp_path):
    job = _job(session, user)
    q.claim(session, worker="w1")
    seen = {}

    def ok(db, j, workdir, on_stage=None):
        seen["dir"] = workdir
        return [{"path": _fake_render(tmp_path), "name": "c.mp4",
                 "duration": 9.0}]

    monkeypatch.setattr(worker, "run_pipeline", ok)
    assert worker.process_job(session, job) == "succeeded"
    assert not os.path.exists(seen["dir"])


# --------------------------------------------------------------------------- #
# output validation
# --------------------------------------------------------------------------- #

def test_a_truncated_render_is_not_promoted(tmp_path):
    """ffmpeg exiting 0 is not proof of a playable file."""
    small = tmp_path / "tiny.mp4"
    small.write_bytes(b"\x00" * 100)
    with pytest.raises(worker.PermanentFailure):
        worker.validate_output(str(small))


def test_a_missing_render_is_not_promoted(tmp_path):
    with pytest.raises(worker.PermanentFailure):
        worker.validate_output(str(tmp_path / "nope.mp4"))


# --------------------------------------------------------------------------- #
# ownership
# --------------------------------------------------------------------------- #

def test_worker_will_not_process_another_users_asset(session, user):
    """Even a crafted job row cannot make the worker read someone else's
    upload: the source lookup is owner-scoped."""
    other = dbmod.User(email="o@example.com", email_normalised="o@example.com",
                       password_hash="x", status=dbmod.UserStatus.active)
    session.add(other)
    session.commit()
    victim_upload = _upload(session, other)

    job, _ = q.enqueue(session, user_id=user.id,
                       source_asset_id=victim_upload.id)
    session.commit()
    with pytest.raises(worker.PermanentFailure):
        worker._source_for_job(session, job)


# --------------------------------------------------------------------------- #
# backoff + graceful shutdown (replaces test_deploy_drain.py)
# --------------------------------------------------------------------------- #

def test_backoff_grows_and_is_bounded():
    assert worker.backoff_seconds(0) <= 1
    assert worker.backoff_seconds(3) <= 8
    assert all(worker.backoff_seconds(50) <= worker.MAX_BACKOFF_SECONDS
               for _ in range(20))


def test_backoff_is_jittered():
    """Without jitter, an outage that fails twenty jobs has them all retry in
    the same instant and knock the provider over again as it recovers."""
    samples = {worker.backoff_seconds(6) for _ in range(30)}
    assert len(samples) > 5


def test_shutdown_flag_stops_the_loop_claiming_new_work(session, user):
    _job(session, user)
    shutdown = worker.Shutdown()
    shutdown.requested = True
    assert worker.run_forever(shutdown=shutdown, once=True) == 0
    assert session.get(dbmod.Job, session.query(dbmod.Job).first().id).status \
        is dbmod.JobStatus.queued, "a drained worker must leave the job queued"


def test_shutdown_starts_unset():
    assert worker.Shutdown().requested is False


def test_heartbeat_observes_cancellation_from_another_session(session, user):
    """The worker session must see cancellation written by the API session."""
    job = _job(session, user)
    q.claim(session, worker="w1")
    other = sessionmaker(bind=session.bind, expire_on_commit=False, future=True)()
    try:
        assert q.request_cancel(other, job_id=job.id, user_id=user.id)
    finally:
        other.close()
    assert q.heartbeat(session, job_id=job.id) is False


def test_pipeline_subprocess_renews_the_lease(session, user, monkeypatch):
    job = _job(session, user)
    q.claim(session, worker="w1")
    before = session.get(dbmod.Job, job.id).heartbeat_at
    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 0)

    result = worker.run_command_with_heartbeat(
        session, job_id=job.id,
        cmd=[sys.executable, "-c",
             "import time; time.sleep(1.2); print('finished')"],
        env=dict(os.environ), cwd=os.getcwd(), timeout=10)

    session.refresh(job)
    assert result.returncode == 0
    assert result.stdout.strip() == "finished"
    assert job.heartbeat_at >= before
    assert job.status is dbmod.JobStatus.running


def test_external_llm_is_off_without_a_provider(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert worker.llm_configured() is False


def test_external_llm_is_on_with_an_explicit_provider_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "configured-for-test")
    assert worker.llm_configured() is True
def test_faceless_disabled_voice_refunds_without_retry(session, user):
    job, _ = q.enqueue(session, user_id=user.id, kind=dbmod.JobKind.faceless,
                       params={"topic": "A private test", "voice": "amy", "beats": 3})
    ent.reserve(session, user_id=user.id, job_id=job.id, credits=3)
    session.commit()
    claimed = q.claim(session, worker="voice-test")
    assert worker.process_job(session, claimed) == "failed"
    session.refresh(job)
    assert job.error_code == "narration_unavailable"
    assert job.attempt_count == 1
    assert ent.balance(session, user.id) == 100
    assert session.query(dbmod.Asset).count() == 0


def test_poll_cancellation_stops_the_child_process(session, user, monkeypatch, tmp_path):
    job = _job(session, user)
    q.claim(session, worker="cancel-test")
    children = []
    real_popen = subprocess.Popen
    def record(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        children.append(proc)
        return proc
    monkeypatch.setattr(worker.subprocess, "Popen", record)
    def cancel(*args):
        raise worker.Cancelled("test cancellation")
    monkeypatch.setattr(worker, "check_cancelled", cancel)
    with pytest.raises(worker.Cancelled):
        worker.run_command_with_heartbeat(
            session, job_id=job.id, cmd=[sys.executable, "-c", "import time; time.sleep(30)"],
            env=dict(os.environ), cwd=str(tmp_path), timeout=10)
    assert children and children[0].poll() is not None


@pytest.mark.skipif(os.environ.get("RUN_AMY_SMOKE") != "1", reason="opt-in installed Piper/FFmpeg smoke")
def test_real_amy_render_settles_private_job(session, user, monkeypatch):
    """Real local voice, cards, encoding, subtitles and worker settlement.

    Only script writing is substituted; no developer keys or provider calls.
    """
    import pathlib
    import voice_config
    root = pathlib.Path(__file__).resolve().parents[1]
    monkeypatch.setenv("PIPER_ENABLED", "true")
    monkeypatch.setenv("APP_ENV", "private_preview")
    monkeypatch.setenv("PIPER_VOICES_DIR", str(root / "assets/piper_voices"))
    monkeypatch.setenv("WHISPER_DEVICE", "cpu")
    monkeypatch.setenv("WHISPER_MODEL", "tiny")
    assert voice_config.voice_available("amy"), voice_config.voice_refusal("amy")
    job, _ = q.enqueue(session, user_id=user.id, kind=dbmod.JobKind.faceless,
                       params={"topic": "Private Amy smoke", "voice": "amy", "beats": 3})
    ent.reserve(session, user_id=user.id, job_id=job.id, credits=3)
    session.commit()
    claimed = q.claim(session, worker="real-voice-smoke")
    real_run = worker.run_command_with_heartbeat
    def synthetic_script(db, **kwargs):
        kwargs["cmd"] = [sys.executable, "-u", "tests/amy_smoke_runner.py", kwargs["cmd"][-1]]
        return real_run(db, **kwargs)
    monkeypatch.setattr(worker, "run_command_with_heartbeat", synthetic_script)
    assert worker.process_job(session, claimed) == "succeeded", job.internal_error
    clips = session.query(dbmod.Asset).filter_by(kind=dbmod.AssetKind.clip).all()
    assert len(clips) == 1 and clips[0].meta["voice"] == "amy"
    assert clips[0].user_id == user.id and clips[0].expires_at
    path = storage.backend().local_path(clips[0].storage_key)
    assert worker.validate_output(path) > 2
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", path],
                           capture_output=True, text=True, check=True)
    streams = json.loads(probe.stdout)["streams"]
    assert any(stream["codec_type"] == "audio" for stream in streams)
    assert ent.balance(session, user.id) == 97
    assert session.query(dbmod.UsageEvent).count() == 1
