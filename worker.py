"""worker.py — the separately runnable video-processing worker.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

    python -m worker            # or: python worker.py

The API does not process video. It validates, reserves credits and enqueues; a
worker claims the row and does the work. That separation is what lets the API
restart mid-job without losing anything, and what stops a slow ffmpeg run from
occupying a request thread.

INVARIANTS THIS FILE EXISTS TO HOLD
-----------------------------------
* **A crash must not duplicate clips.** Artifacts are written under a
  deterministic key derived from (job, clip index), and `attach_clip` is a
  no-op when that key already exists. A retry re-runs the work but converges on
  the same rows.
* **A crash must not consume credits.** Settlement happens once, at a terminal
  state, through `entitlements`, whose commit/release are idempotent.
* **Output is validated before it is promoted.** ffmpeg exiting 0 is not proof
  of a playable file. Nothing enters private storage until it probes as real
  video with a non-zero duration.
* **Cancellation is checked between expensive stages**, not only at the start —
  a user who cancels during transcription should not wait out a reframe.
* **Temporary files are always cleaned**, including on crash, because the temp
  directory is the one thing that survives a failed job and fills a disk.
"""

import json
import logging
import os
import random
import shutil
import signal
import subprocess
import threading
import sys
import tempfile
import time
from datetime import timedelta

from sqlalchemy import select

# Read operator settings before modules freeze database/storage configuration.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import entitlements
import job_errors
import job_logs
import jobqueue
import provider_config
import source_urls
import storage
from db import (Asset, AssetKind, Job, JobKind, JobStatus, SessionLocal,
                User, utcnow)

log = logging.getLogger("worker")

POLL_IDLE_SECONDS = float(os.environ.get("WORKER_POLL_SECONDS", "5"))
HEARTBEAT_SECONDS = int(os.environ.get("JOB_HEARTBEAT_SECONDS", "30"))
MAX_BACKOFF_SECONDS = int(os.environ.get("WORKER_MAX_BACKOFF", "300"))


# --------------------------------------------------------------------------- #
# stages — persisted, and progress is monotonic
# --------------------------------------------------------------------------- #

STAGES = [
    ("queued", 0),
    ("validating", 5),
    ("probing", 10),
    ("transcribing", 30),
    ("selecting", 45),
    ("reframing", 65),
    ("captioning", 80),
    ("encoding", 88),
    ("quality_review", 92),
    ("storing", 95),
    ("completed", 100),
]
STAGE_PROGRESS = dict(STAGES)
TERMINAL_STAGES = {"completed", "failed", "cancelled"}


def llm_configured() -> bool:
    """Is any external LLM provider configured?

    Transcript text leaves the machine when one is, which is a disclosure
    obligation, so the absence of a key must mean *off* rather than a default
    provider quietly taking over.
    """
    return bool(os.environ.get("LLM_API_KEY", "").strip()
                or os.environ.get("GEMINI_API_KEY", "").strip())


class Cancelled(Exception):
    """Raised when the owner cancelled mid-flight. Not a failure."""


class PermanentFailure(Exception):
    """Something about the input cannot be fixed by trying again."""


# --------------------------------------------------------------------------- #
# graceful shutdown
# --------------------------------------------------------------------------- #

class Shutdown:
    """SIGTERM/SIGINT stops us claiming new work, but lets the job in hand
    finish. Killing mid-encode would strand a lease and waste the compute
    already spent."""

    def __init__(self):
        self.requested = False

    def install(self):
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, self._handle)
            except ValueError:
                pass          # not on the main thread (tests)
        return self

    def _handle(self, signum, _frame):
        if self.requested:
            log.warning("second signal; exiting immediately")
            sys.exit(1)
        self.requested = True
        log.info("shutdown requested; finishing current job then stopping",
                 extra={"signal": signum})


# --------------------------------------------------------------------------- #
# retry backoff
# --------------------------------------------------------------------------- #

def backoff_seconds(attempt: int) -> float:
    """Exponential with full jitter.

    Jitter matters more than the exponent here: without it, a provider outage
    that fails twenty jobs at once has them all retry in the same instant and
    knock the provider over again as it recovers."""
    ceiling = min(MAX_BACKOFF_SECONDS, 2 ** max(0, attempt))
    return random.uniform(0, ceiling)


# --------------------------------------------------------------------------- #
# progress
# --------------------------------------------------------------------------- #

def stage_ceiling(stage: str) -> int:
    """Where the NEXT stage begins - the top of this stage's band."""
    names = [name for name, _ in STAGES]
    try:
        return STAGES[names.index(stage) + 1][1]
    except (ValueError, IndexError):
        return STAGE_PROGRESS.get(stage, 100)


def set_stage(db, job_id: str, stage: str, fraction: float | None = None) -> None:
    """Persist stage and progress. Monotonic: a later stage never lowers the
    number, so a retry re-entering an early stage cannot make the bar go
    backwards under the user.

    `fraction` is how far through this stage the work is, 0 to 1, and it moves
    the number WITHIN the stage's own band rather than jumping to the next.
    Scene building is the reason it exists: on a cinematic short it is seven
    beats of retrieval and vision checks, twenty minutes on a bad day, and it
    used to sit on one number for all of it. A creator watching a bar that has
    not moved in ten minutes is looking at a frozen render, whatever the
    process is actually doing.

    Real work completed, never a timer. A bar that advances on elapsed time is
    a bar that keeps advancing after the thing has hung.
    """
    job = db.get(Job, job_id)
    if job is None:
        return
    target = STAGE_PROGRESS.get(stage, job.progress)
    if fraction is not None and stage in STAGE_PROGRESS:
        span = max(0, stage_ceiling(stage) - STAGE_PROGRESS[stage])
        # One short of the ceiling: this stage finishing is what claims the
        # next stage's number, and arriving there early says a thing that has
        # not happened yet.
        target = STAGE_PROGRESS[stage] + min(span - 1 if span else 0,
                                             int(span * max(0.0, min(1.0, fraction))))
    job.stage = stage
    job.progress = max(job.progress or 0, target)
    job.heartbeat_at = utcnow()
    db.commit()


def pulse_long_pipeline(db, job_id: str, started: float) -> None:
    """Keep the legacy clip progress honest while its subprocess is opaque.

    main.py performs selection, reframing, captioning and encoding in one child
    process, so there is no safe stage boundary to persist until it exits. A
    bounded time-based pulse shows that the durable heartbeat is alive without
    pretending a later stage has completed.
    """
    job = db.get(Job, job_id)
    if job is None:
        db.rollback()
        return
    elapsed = max(0.0, time.monotonic() - started)
    target = min(64, 45 + int(elapsed // 45))
    if target > (job.progress or 0):
        job.progress = target
        job.heartbeat_at = utcnow()
    
    # Always commit to return the connection to the pool, preventing connection
    # exhaustion during long pipeline processes (e.g. ffmpeg encoding).
    db.commit()


def check_cancelled(db, job_id: str) -> None:
    """Call between expensive stages."""
    try:
        job = db.get(Job, job_id, execution_options={"populate_existing": True})
    except Exception:
        db.rollback()
        job = db.get(Job, job_id, execution_options={"populate_existing": True})
    if job is None:
        raise Cancelled("job disappeared")
    from approval_beta import require_generation
    from api_security import SafeError
    try:
        require_generation(db, job.user_id, job.id)
    except SafeError as exc:
        raise Cancelled(exc.detail) from None
    if job.cancel_requested_at is not None or job.status is JobStatus.cancelled:
        raise Cancelled("cancelled by owner")
    
    # Ensure the transaction is closed after reading so the connection is
    # released back to the pool during the polling loop.
    db.commit()


# --------------------------------------------------------------------------- #
# output validation
# --------------------------------------------------------------------------- #

def probe_duration(path: str) -> float:
    """Seconds, or 0.0. Argument list, never a shell string — a filename is
    attacker-influenced and must never be parsed by a shell."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=60)
        return float((out.stdout or "0").strip() or 0)
    except (subprocess.SubprocessError, ValueError, OSError):
        return 0.0


def validate_output(path: str, *, min_bytes: int = 50_000,
                    min_seconds: float = 0.5) -> float:
    """Prove a rendered file is real video before promoting it.

    ffmpeg exiting 0 is not sufficient: a killed encode leaves a small file
    with a header and no frames, which would otherwise ship as a clip that
    plays for zero seconds."""
    if not os.path.isfile(path):
        raise PermanentFailure("render produced no file")
    size = os.path.getsize(path)
    if size < min_bytes:
        raise PermanentFailure(f"render produced {size} bytes")
    duration = probe_duration(path)
    if duration < min_seconds:
        raise PermanentFailure("render produced no playable video")
    return duration


def _stop_process(proc: subprocess.Popen) -> None:
    """Stop the pipeline and any ffmpeg children it started."""
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (AttributeError, ProcessLookupError, PermissionError, OSError):
        proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (AttributeError, ProcessLookupError, PermissionError, OSError):
            proc.kill()
        proc.wait(timeout=10)


def _drain(stream, collected, started, label, echo):
    """Read a child pipe to EOF, collecting every line and optionally logging
    it with the time elapsed since the process started.

    Runs on its own thread. Reading both pipes concurrently is what makes it
    safe to wait on the process without communicate(): a child that fills the
    64KB pipe buffer while nobody reads it blocks forever, and a long encode
    produces far more than 64KB of progress output.
    """
    try:
        for line in iter(stream.readline, ""):
            collected.append(line)
            if echo:
                text = line.rstrip()
                if text:
                    # Redacted: pipeline output carries provider URLs and
                    # occasionally an argv with a key in it.
                    #
                    # `collected` keeps the FULL line either way - that is what
                    # gets persisted - so this cap only shortens what reaches
                    # the journal. A structured trace is exempt: it is one JSON
                    # object written to be read back, and a cap slices it
                    # mid-object into something no parser can use.
                    safe = job_errors.redact(text)
                    if "TRACE_SHOT" not in safe and "TRACE_JOB" not in safe:
                        safe = safe[:400]
                    log.info("[+%6.1fs] %s %s",
                             time.monotonic() - started, label, safe)
    except Exception:                      # pragma: no cover - pipe teardown
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass


def run_command_with_heartbeat(db, *, job_id: str, cmd: list[str], env: dict,
                               cwd: str, timeout: int, on_tick=None,
                               echo_output: bool = False
                               ) -> subprocess.CompletedProcess:
    """Run the media pipeline while renewing its durable job lease.

    ``subprocess.run`` can remain blocked for an hour-long encode. During that
    time a second worker would reasonably conclude that the first worker died.
    Polling also lets a cancellation written by the API stop the process tree
    instead of waiting for the complete encode.

    With ``echo_output`` the child's stdout and stderr are streamed into the
    log as they arrive, each line stamped with the seconds elapsed since the
    process started. The clip pipeline is a single opaque subprocess, so
    without this the worker records "claimed" and then "job succeeded" eleven
    minutes later with nothing in between, and there is no way to know which
    stage the eleven minutes went on. Off by default because the callers that
    parse stdout as JSON should not have it echoed line by line.
    """
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        env=env, cwd=cwd, start_new_session=True, bufsize=1)
    started = time.monotonic()
    deadline = started + timeout
    next_heartbeat = time.monotonic()

    out_lines: list[str] = []
    err_lines: list[str] = []
    readers = [
        threading.Thread(target=_drain,
                         args=(proc.stdout, out_lines, started, "|", echo_output),
                         daemon=True),
        threading.Thread(target=_drain,
                         args=(proc.stderr, err_lines, started, "!", echo_output),
                         daemon=True),
    ]
    for reader in readers:
        reader.start()

    def finish():
        for reader in readers:
            reader.join(timeout=10)
        return subprocess.CompletedProcess(
            cmd, proc.returncode, stdout="".join(out_lines),
            stderr="".join(err_lines))

    while True:
        now = time.monotonic()
        if now >= deadline:
            _stop_process(proc)
            raise subprocess.TimeoutExpired(cmd, timeout)

        try:
            proc.wait(timeout=min(1.0, max(0.05, deadline - now)))
            return finish()
        except subprocess.TimeoutExpired:
            try:
                check_cancelled(db, job_id)
                if on_tick:
                    on_tick()
                if time.monotonic() >= next_heartbeat:
                    if not jobqueue.heartbeat(db, job_id=job_id):
                        raise Cancelled("cancelled by owner")
                    next_heartbeat = time.monotonic() + max(1, HEARTBEAT_SECONDS)
            except BaseException:
                _stop_process(proc)
                raise
        except BaseException:
            _stop_process(proc)
            raise


# --------------------------------------------------------------------------- #
# artifacts — idempotent
# --------------------------------------------------------------------------- #

def artifact_key(job_id: str, index: int) -> str:
    """Deterministic per (job, clip). A retry re-uses the same key, so a
    crashed attempt cannot leave a second copy of the same clip behind."""
    return f"clip-{job_id.replace('-', '')}-{index:03d}"


def attach_clip(db, *, job: Job, index: int, source_path: str,
                display_name: str, duration: float,
                retention_hours: int | None = None,
                meta: dict | None = None) -> Asset:
    """Promote a validated render into private storage and record it.

    Idempotent on (job, index): if the row already exists the render is
    discarded rather than duplicated."""
    key = artifact_key(job.id, index)

    existing = db.execute(
        select(Asset).where(Asset.storage_key == key)
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    stored = storage.backend().import_file(key, source_path, "video/mp4")
    hours = retention_hours if retention_hours is not None \
        else entitlements.BETA_PLAN["retention_hours"]

    asset = Asset(
        user_id=job.user_id, job_id=job.id, kind=AssetKind.clip,
        storage_key=key, display_name=storage.safe_display_name(display_name),
        content_type="video/mp4", size_bytes=stored.size_bytes,
        duration_seconds=duration, completed_at=utcnow(),
        expires_at=utcnow() + timedelta(hours=hours),
        meta={"index": index, **(meta or {})})
    db.add(asset)
    db.commit()
    return asset


# --------------------------------------------------------------------------- #
# the pipeline call
# --------------------------------------------------------------------------- #

def _source_for_job(db, job: Job) -> Asset:
    """Owner-scoped: the source must belong to the job's user. A job whose
    asset was reassigned, or crafted with someone else's asset id, gets
    nothing."""
    asset = db.execute(
        select(Asset).where(Asset.id == job.source_asset_id,
                            Asset.user_id == job.user_id,
                            Asset.kind == AssetKind.upload,
                            Asset.deleted_at.is_(None))
    ).scalar_one_or_none()
    if asset is None:
        raise PermanentFailure("source file is no longer available")
    return asset


def _youtube_metadata(db, job: Job, source: Asset, url: str,
                      workdir: str) -> dict:
    """Read trusted duration/title data before downloading the video bytes.

    yt-dlp runs as a bounded child process so the worker keeps heartbeating and
    cancellation remains responsive during a slow YouTube response.
    """
    probe_dir = os.path.join(workdir, ".youtube-access-check")
    os.makedirs(probe_dir, mode=0o700, exist_ok=True)
    cmd = [
        sys.executable, "-m", "yt_dlp",
        "--dump-single-json", "--no-simulate", "--test", "--no-playlist",
        "--socket-timeout", "20", "--retries", "1",
        "--extractor-retries", "1", "--no-warnings",
        # A refused player client 403s on the data request while still
        # answering metadata, so this list is shared with the download
        # stage via source_urls and cannot drift out of sync with it.
        "--extractor-args",
        source_urls.youtube_player_client_arg(),
        "-f", "best[height<=1080]/best",
        "-o", os.path.join(probe_dir, "probe.%(ext)s"),
        url,
    ]
    proc = run_command_with_heartbeat(
        db, job_id=job.id, cmd=cmd, env=dict(os.environ),
        cwd=os.path.dirname(os.path.abspath(__file__)), timeout=90)
    shutil.rmtree(probe_dir, ignore_errors=True)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "")[-1200:]
        raise RuntimeError(f"youtube metadata unavailable: {detail}")
    try:
        metadata = json.loads(proc.stdout)
        duration = float(metadata.get("duration") or 0)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise PermanentFailure("youtube returned unreadable metadata") from exc

    if metadata.get("is_live") or metadata.get("live_status") == "is_live":
        raise PermanentFailure("live streams cannot be processed")
    if duration <= 0:
        raise PermanentFailure("youtube video duration is unavailable")
    max_seconds = entitlements.BETA_PLAN["max_source_seconds"]
    if duration > max_seconds:
        raise PermanentFailure(
            f"video is longer than the {max_seconds // 60} minute limit")

    required = entitlements.credits_for_duration(duration)
    try:
        entitlements.resize_held_reservation_for_job(
            db, job_id=job.id, credits=required)
    except entitlements.InsufficientCredits as exc:
        raise PermanentFailure(
            f"not enough credits: this video needs {exc.required}, "
            f"account has {exc.available}") from exc

    current_meta = source.meta if isinstance(source.meta, dict) else {}
    source.duration_seconds = duration
    source.display_name = storage.safe_display_name(
        metadata.get("title") or source.display_name)
    source.meta = {**current_meta, "title": source.display_name,
                   "durationSeconds": duration}
    db.commit()
    return metadata


def run_pipeline(db, job: Job, workdir: str, *, on_stage=None) -> list[dict]:
    """Drive the retained upload-to-clips pipeline.

    Returns [{path, name, duration}]. The media work lives in main.py, which
    this does not reimplement. Remote input is restricted to the canonical
    YouTube pointer stored on an owner-scoped source asset.
    """
    stage = on_stage or (lambda s, f=None: None)

    stage("validating")
    source = _source_for_job(db, job)
    source_meta = source.meta if isinstance(source.meta, dict) else {}
    source_type = source_meta.get("sourceType")

    stage("probing")
    if source_type == "youtube":
        try:
            remote_url = source_urls.canonical_youtube_url(
                source_meta.get("sourceUrl", ""))
        except source_urls.SourceUrlError as exc:
            raise PermanentFailure("youtube source is no longer valid") from exc
        _youtube_metadata(db, job, source, remote_url, workdir)
        local = None
    else:
        local = storage.backend().local_path(source.storage_key)
        if local is None:
            # Remote storage (Cloudflare R2 / S3): download to isolated temp workspace
            if not storage.backend().exists(source.storage_key):
                raise PermanentFailure("source file does not exist in storage")
            downloaded = os.path.join(workdir, "source_upload.mp4")
            with storage.backend().open_stream(source.storage_key) as stream, open(downloaded, "wb") as out_f:
                shutil.copyfileobj(stream, out_f)
            local = downloaded
        duration = probe_duration(local)
        if duration <= 0:
            raise PermanentFailure("that file could not be read as a video")
        max_seconds = entitlements.BETA_PLAN["max_source_seconds"]
        if duration > max_seconds:
            raise PermanentFailure(
                f"video is longer than the {max_seconds // 60} minute limit")

    check_cancelled(db, job.id)
    stage("transcribing")

    params = job.params if isinstance(job.params, dict) else {}

    # main.py owns transcription, moment selection, reframing and captioning.
    # It is invoked as a subprocess with an argument list (never a shell
    # string) so a filename cannot be interpreted as shell syntax.
    cmd = [sys.executable, "-u", "main.py"]
    if source_type == "youtube":
        cmd.extend(["-u", remote_url])
    else:
        source_copy = os.path.join(workdir, "source.mp4")
        shutil.copyfile(local, source_copy)
        cmd.extend(["-i", source_copy])
    cmd.extend(["-o", workdir, "--format", "vertical"])

    # External LLM use is optional and must be off when nothing is configured.
    # Without a provider there is no moment picker, so rather than fail we
    # convert the whole video instead of selecting highlights from it. This
    # fallback is deliberately basic: one vertical clip without AI selection.
    if not llm_configured():
        cmd.append("--skip-analysis")
        log.info("no LLM provider configured; converting without selection",
                 extra={"job_id": job.id})
    env = dict(os.environ)
    # Without this Python block-buffers stdout when it is a pipe, and
    # every progress line arrives at once when the process exits -
    # which defeats the point of streaming them.
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    check_cancelled(db, job.id)
    stage("selecting")

    pulse_started = time.monotonic()
    proc = run_command_with_heartbeat(
        db, job_id=job.id, cmd=cmd, env=env,
        cwd=os.path.dirname(os.path.abspath(__file__)),
        timeout=int(os.environ.get("WORKER_JOB_TIMEOUT", "5400")),
        on_tick=lambda: pulse_long_pipeline(db, job.id, pulse_started),
        echo_output=True)
    if proc.returncode != 0:
        tail = (proc.stdout or "")[-4000:] + (proc.stderr or "")[-2000:]
        raise RuntimeError(tail or "pipeline exited non-zero")

    check_cancelled(db, job.id)
    stage("reframing")
    stage("captioning")
    stage("encoding")

    produced = []
    for name in sorted(os.listdir(workdir)):
        if not name.endswith(".mp4") or name == "source.mp4":
            continue
        if not name.startswith("subtitled_"):
            continue                      # prefer the captioned deliverable
        produced.append(os.path.join(workdir, name))

    if not produced:
        # Fall back to any rendered clip if captioning was skipped.
        produced = [os.path.join(workdir, n) for n in sorted(os.listdir(workdir))
                    if n.endswith(".mp4") and n != "source.mp4"
                    and not n.startswith("temp_")]

    if not produced:
        raise PermanentFailure("no clips could be made from that video")

    target = int(params.get("targetClips") or 3)
    out = []
    for i, path in enumerate(produced[:target]):
        clip_duration = validate_output(path)
        out.append({"path": path, "name": os.path.basename(path),
                    "duration": clip_duration})
    return out


# --------------------------------------------------------------------------- #
# one job
# --------------------------------------------------------------------------- #

def dispatch_pipeline(db, job: Job, workdir: str, *, on_stage) -> list[dict]:
    """Route a job to the pipeline for its kind.

    Every kind returns the same shape - [{path, name, duration, meta?}] - so
    everything after this point (validation, promotion to private storage,
    credit settlement, retention) is identical regardless of which tool
    produced the file. That uniformity is the whole point of the discriminator:
    a new tool inherits the guarantees instead of reimplementing them.
    """
    kind = getattr(job, "kind", None) or JobKind.clip

    if kind in (JobKind.faceless, JobKind.ranking):
        return run_tool_pipeline(db, job, workdir, on_stage=on_stage)

    return run_pipeline(db, job, workdir, on_stage=on_stage)


class ReviewRequired(Exception):
    def __init__(self, review):
        self.review = review


def run_tool_pipeline(db, job: Job, workdir: str, *, on_stage) -> list[dict]:
    """Keep leases and cancellation live throughout TTS/download/encoding."""
    payload = os.path.join(workdir, "tool-input.json")
    report = os.path.join(workdir, "tool-stage.txt")
    manifest = os.path.join(workdir, "tool-result.json")
    with open(payload, "w", encoding="utf-8") as handle:
        json.dump({"kind": job.kind.value, "params": job.params,
                   "job_id": job.id, "user_id": job.user_id}, handle)
    last_stage = None

    def progress():
        nonlocal last_stage
        try:
            with open(report, encoding="utf-8") as handle:
                line = handle.read(64).strip()
        except FileNotFoundError:
            return
        # "reframing" or "reframing 4/21". The count is optional so a tool that
        # reports only stage names keeps working unchanged.
        stage, _, counted = line.partition(" ")
        fraction = None
        if counted:
            done, _, total = counted.partition("/")
            try:
                fraction = int(done) / max(1, int(total))
            except ValueError:
                fraction = None
        if stage not in STAGE_PROGRESS:
            return
        if stage != last_stage or fraction is not None:
            on_stage(stage, fraction)
            last_stage = stage

    child_env = dict(os.environ)
    # The child must account against the parent's exact environment database,
    # including when a caller supplies a non-default Session (tests/operations).
    child_env["DATABASE_URL"] = db.get_bind().url.render_as_string(hide_password=False)
    started = time.monotonic()
    proc = run_command_with_heartbeat(
        db, job_id=job.id,
        cmd=[sys.executable, "-u", "tool_runner.py", workdir],
        env=child_env, cwd=os.path.dirname(os.path.abspath(__file__)),
        timeout=int(os.environ.get("WORKER_JOB_TIMEOUT", "5400")),
        on_tick=progress,
        # Safe here, unlike for a caller that parses the child's stdout: the
        # tool pipeline returns its result in tool-result.json, so stdout is
        # pure progress narration. Without this the worker recorded "claimed"
        # and then "job succeeded" six minutes later with nothing between, and
        # a render that came out wrong could not be explained at all.
        echo_output=True)
    # Kept whether or not it worked. A failure is usually reproducible; a
    # SUCCESS that came out wrong is the one nobody can reconstruct, because
    # nothing about it looked worth keeping at the time.
    job_logs.write(job.id, kind=str(job.kind.value), stdout=proc.stdout,
                   stderr=proc.stderr, returncode=proc.returncode,
                   seconds=time.monotonic() - started, log=log.warning)
    if proc.returncode:
        raise RuntimeError((proc.stderr or proc.stdout or "tool render failed")[-6000:])
    check_cancelled(db, job.id)
    progress()
    with open(manifest, encoding="utf-8") as handle:
        clips = json.load(handle)
    if isinstance(clips, dict) and clips.get('review'):
        raise ReviewRequired(clips['review'])
    if not isinstance(clips, list) or not clips:
        raise PermanentFailure("no clips could be made")
    for clip in clips:
        path = os.path.realpath(clip["path"])
        if os.path.commonpath([path, os.path.realpath(workdir)]) != os.path.realpath(workdir):
            raise PermanentFailure("render path outside job workspace")
        clip["duration"] = validate_output(path)
        clip["path"] = path
    return clips


def review_outputs(db, job, clips, workdir):
    """Bounded optional review, with the same cancellation/lease protection as rendering."""
    import quality_critic
    if not quality_critic.enabled():
        for clip in clips:
            clip["meta"] = {**(clip.get("meta") or {}), "qualityReview":
                           quality_critic.unavailable("disabled", "Quality review is switched off.")}
        return
    set_stage(db, job.id, "quality_review")
    for index, clip in enumerate(clips):
        check_cancelled(db, job.id)
        existing = db.scalar(select(Asset).where(
            Asset.storage_key == artifact_key(job.id, index), Asset.user_id == job.user_id))
        if existing is not None:
            continue
        report = quality_critic.unavailable("error", "Quality review could not finish. Your export is available.")
        if index >= 3:
            report = quality_critic.unavailable("unavailable", "Automatic review is limited to three exports per job.")
        else:
            try:
                with open(os.path.join(workdir, "critic-input.json"), "w") as handle:
                    json.dump({"path": clip["path"]}, handle)
                # Remove only the previous temporary review so a failed child
                # cannot attach another clip's report.
                previous = os.path.join(workdir, "critic-result.json")
                if os.path.exists(previous):
                    os.unlink(previous)
                proc = run_command_with_heartbeat(
                    db, job_id=job.id,
                    cmd=[sys.executable, "-u", "quality_critic.py", workdir],
                    env=dict(os.environ), cwd=os.path.dirname(os.path.abspath(__file__)),
                    timeout=180)
                if proc.returncode == 0:
                    with open(previous, encoding="utf-8") as handle:
                        report = json.loads(handle.read(128 * 1024))
            except Cancelled:
                raise
            except Exception:
                log.warning("quality review unavailable", extra={"job_id": job.id})
        check_cancelled(db, job.id)
        clip["meta"] = {**(clip.get("meta") or {}), "qualityReview": report}


def process_job(db, job: Job, *, redis_client=None) -> str:
    """Run one claimed job to a terminal state. Returns the final status."""
    workdir = tempfile.mkdtemp(prefix=f"job-{job.id[:8]}-")
    started = time.time()
    try:
        from approval_beta import require_generation
        from api_security import SafeError
        try:
            require_generation(db, job.user_id, job.id)
        except SafeError as exc:
            raise PermanentFailure(exc.detail) from None
        clips = dispatch_pipeline(
            db, job, workdir,
            on_stage=lambda s, f=None: set_stage(db, job.id, s, f))

        review_outputs(db, job, clips, workdir)
        set_stage(db, job.id, "storing")
        for i, clip in enumerate(clips):
            attach_clip(db, job=job, index=i, source_path=clip["path"],
                        display_name=clip["name"], duration=clip["duration"],
                        meta=clip.get("meta"))

        if not jobqueue.succeed(db, job_id=job.id, quantity=time.time() - started):
            db.refresh(job)
            if job.status == JobStatus.cancelled:
                raise Cancelled()
        # Exactly once: commit_for_job is a no-op on an already-settled
        # reservation, so a replayed completion cannot double-charge.
        entitlements.commit_for_job(db, job_id=job.id,
                                    quantity=time.time() - started)
        db.commit()
        set_stage(db, job.id, "completed")
        log.info("job succeeded", extra={"job_id": job.id,
                                         "clips": len(clips)})
        return JobStatus.succeeded.value

    except ReviewRequired as exc:
        from db import TERMINAL_JOB_STATUSES
        db.refresh(job)
        if job.cancel_requested_at or job.status in TERMINAL_JOB_STATUSES:
            entitlements.release_for_job(db, job_id=job.id)
            db.commit()
            return job.status.value
        job.params = {**(job.params or {}), 'review_result': exc.review, 'review_approved': False}
        job.status = JobStatus.queued
        job.stage = 'awaiting_review'
        job.progress = 50
        job.claimed_by = None
        jobqueue._close_attempt(db, job, 'review')
        db.commit()
        return 'awaiting_review'

    except Cancelled:
        jobqueue.mark_cancelled(db, job_id=job.id)
        entitlements.release_for_job(db, job_id=job.id)
        db.commit()
        log.info("job cancelled", extra={"job_id": job.id})
        return JobStatus.cancelled.value

    except PermanentFailure as exc:
        return _fail(db, job, str(exc), retryable=False,
                     redis_client=redis_client)

    except subprocess.TimeoutExpired:
        return _fail(db, job, "processing timed out", retryable=True,
                     redis_client=redis_client)

    except Exception as exc:                       # noqa: BLE001
        return _fail(db, job, f"{type(exc).__name__}: {exc}", retryable=None,
                     redis_client=redis_client)

    finally:
        # Always, including on crash: the temp tree is the one thing a failed
        # job leaves behind, and it fills the disk.
        shutil.rmtree(workdir, ignore_errors=True)


def _fail(db, job: Job, raw: str, *, retryable, redis_client=None) -> str:
    """Classify, record safely, and settle credits only at a terminal state."""
    code, kind, _ = job_errors.classify(raw)
    if retryable is None:
        retryable = kind == job_errors.TRANSIENT

    attempts_left = job.attempt_count < job.max_attempts
    message = job_errors.user_message(
        raw, attempts_remaining=bool(retryable and attempts_left))

    terminal = jobqueue.fail(
        db, job_id=job.id, error_code=code, user_message=message,
        internal_error=job_errors.redact(raw), retryable=bool(retryable),
        redis_client=redis_client)

    if terminal:
        # Only now: a requeued job keeps its hold, or the retry runs unpaid.
        entitlements.release_for_job(db, job_id=job.id)
        db.commit()
        set_stage(db, job.id, "failed")
        log.warning("job failed terminally",
                    extra={"job_id": job.id, "code": code})
        return JobStatus.failed.value

    log.info("job will retry", extra={"job_id": job.id, "code": code,
                                      "attempt": job.attempt_count})
    return JobStatus.queued.value


# --------------------------------------------------------------------------- #
# loop
# --------------------------------------------------------------------------- #

def run_forever(*, redis_client=None, once: bool = False,
                shutdown: Shutdown | None = None) -> int:
    shutdown = shutdown or Shutdown().install()
    worker = jobqueue.worker_id()
    # Say it once at startup rather than leaving a credentials file
    # readable by every account on the box.
    provider_config.warn_on_insecure_env_file(log=log)
    import voice_config
    voice_config.assert_startup_safe(log=log)
    log.info("worker started", extra={
        "worker": worker,
        # Presence only. Never the value, and never the fingerprint
        # of a key we are about to use in a subprocess.
        "llm": provider_config.feature_available("moment_selection"),
    })

    processed = 0
    idle_rounds = 0
    while not shutdown.requested:
        db = SessionLocal()
        try:
            # Startup and periodic reconciliation: a worker that died mid-job
            # leaves a claimed row nobody will ever finish.
            if idle_rounds % 12 == 0:
                jobqueue.reconcile_stale(db, redis_client=redis_client)
                import usage_ledger
                usage_ledger.reconcile(db)
                db.commit()
                import narration_provider
                narration_provider.cleanup_cache()

            job = jobqueue.claim(db, worker=worker)
            if job is None:
                idle_rounds += 1
                if once:
                    break
                jobqueue.wait_for_work(redis_client, timeout=POLL_IDLE_SECONDS)
                continue

            idle_rounds = 0
            log.info("claimed", extra={"job_id": job.id, "worker": worker})
            process_job(db, job, redis_client=redis_client)
            processed += 1
            if once:
                break
        except Exception:                          # noqa: BLE001
            # The loop must survive anything a single job can do to it.
            log.exception("worker loop error")
            time.sleep(min(POLL_IDLE_SECONDS, 5))
        finally:
            db.close()

    log.info("worker stopped", extra={"worker": worker, "processed": processed})
    return processed


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    redis_client = None
    url = os.environ.get("REDIS_URL", "").strip()
    if url:
        try:
            import redis as redis_lib
            redis_client = redis_lib.Redis.from_url(url)
            redis_client.ping()
            log.info("queue notifications enabled")
        except Exception:
            log.warning("Redis unavailable; polling the database instead")
            redis_client = None
    run_forever(redis_client=redis_client)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
