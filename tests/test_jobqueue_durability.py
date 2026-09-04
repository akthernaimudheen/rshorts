"""Durable job state: claiming, heartbeats, stale recovery, terminal states.

FIRST-PARTY TEST. Upstream kept jobs in a module dict, so an API restart lost
in-flight work and a crashed worker stranded a job forever. These cover the
replacement.
"""

from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import db
import entitlements as ent
import jobqueue as q


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'j.sqlite3'}",
                           future=True,
                           connect_args={"check_same_thread": False})
    db.Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False, future=True)()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture()
def user(session):
    u = db.User(email="u@example.test", email_normalised="u@example.test",
                password_hash="x", status=db.UserStatus.active)
    session.add(u)
    session.commit()
    return u


# --------------------------------------------------------------------------- #
# enqueue + idempotency
# --------------------------------------------------------------------------- #

def test_enqueued_job_is_persisted_not_in_memory(session, user):
    job, created = q.enqueue(session, user_id=user.id)
    session.commit()
    assert created and job.status is db.JobStatus.queued
    # Re-read through a fresh identity map: the row is really in the database.
    session.expunge_all()
    assert session.get(db.Job, job.id).status is db.JobStatus.queued


def test_same_idempotency_key_returns_the_first_job(session, user):
    a, created_a = q.enqueue(session, user_id=user.id, idempotency_key="k1")
    b, created_b = q.enqueue(session, user_id=user.id, idempotency_key="k1")
    session.commit()
    assert a.id == b.id
    assert created_a is True and created_b is False


def test_different_users_may_reuse_a_key(session, user):
    other = db.User(email="o@example.test", email_normalised="o@example.test",
                    password_hash="x", status=db.UserStatus.active)
    session.add(other)
    session.commit()
    a, _ = q.enqueue(session, user_id=user.id, idempotency_key="same")
    b, _ = q.enqueue(session, user_id=other.id, idempotency_key="same")
    session.commit()
    assert a.id != b.id


# --------------------------------------------------------------------------- #
# claiming
# --------------------------------------------------------------------------- #

def test_claim_takes_a_queued_job(session, user):
    job, _ = q.enqueue(session, user_id=user.id)
    session.commit()
    claimed = q.claim(session, worker="w1")
    assert claimed.id == job.id
    assert claimed.status is db.JobStatus.claimed
    assert claimed.claimed_by == "w1"
    assert claimed.attempt_count == 1


def test_a_job_is_claimed_by_only_one_worker(session, user):
    q.enqueue(session, user_id=user.id)
    session.commit()
    first = q.claim(session, worker="w1")
    second = q.claim(session, worker="w2")
    assert first is not None
    assert second is None, "two workers must not hold the same job"


def test_claim_returns_none_when_idle(session, user):
    assert q.claim(session, worker="w1") is None


def test_claim_records_an_attempt_row(session, user):
    job, _ = q.enqueue(session, user_id=user.id)
    session.commit()
    q.claim(session, worker="w1")
    attempts = session.query(db.JobAttempt).filter_by(job_id=job.id).all()
    assert len(attempts) == 1 and attempts[0].worker_id == "w1"


def test_exhausted_jobs_are_not_reclaimed(session, user):
    job, _ = q.enqueue(session, user_id=user.id, max_attempts=1)
    session.commit()
    q.claim(session, worker="w1")
    job.heartbeat_at = db.utcnow() - q.STALE_AFTER - timedelta(minutes=5)
    session.commit()
    assert q.claim(session, worker="w2") is None


# --------------------------------------------------------------------------- #
# heartbeat + cancellation
# --------------------------------------------------------------------------- #

def test_heartbeat_moves_claimed_to_running(session, user):
    job, _ = q.enqueue(session, user_id=user.id)
    session.commit()
    q.claim(session, worker="w1")
    assert q.heartbeat(session, job_id=job.id, progress=30, stage="transcribe")
    assert session.get(db.Job, job.id).status is db.JobStatus.running
    assert session.get(db.Job, job.id).progress == 30


def test_heartbeat_reports_false_once_cancelled(session, user):
    """This is how a running worker learns to stop."""
    job, _ = q.enqueue(session, user_id=user.id)
    session.commit()
    q.claim(session, worker="w1")
    q.request_cancel(session, job_id=job.id, user_id=user.id)
    assert q.heartbeat(session, job_id=job.id) is False


def test_cancel_is_scoped_to_the_owner(session, user):
    job, _ = q.enqueue(session, user_id=user.id)
    session.commit()
    assert q.request_cancel(session, job_id=job.id,
                            user_id="someone-else") is False


def test_queued_job_cancels_immediately(session, user):
    job, _ = q.enqueue(session, user_id=user.id)
    session.commit()
    q.request_cancel(session, job_id=job.id, user_id=user.id)
    assert session.get(db.Job, job.id).status is db.JobStatus.cancelled


# --------------------------------------------------------------------------- #
# terminal states
# --------------------------------------------------------------------------- #

def test_success_is_terminal_and_idempotent(session, user):
    job, _ = q.enqueue(session, user_id=user.id)
    session.commit()
    q.claim(session, worker="w1")
    assert q.succeed(session, job_id=job.id) is True
    assert q.succeed(session, job_id=job.id) is False
    assert session.get(db.Job, job.id).progress == 100


def test_retryable_failure_requeues_until_attempts_run_out(session, user):
    job, _ = q.enqueue(session, user_id=user.id, max_attempts=2)
    session.commit()

    q.claim(session, worker="w1")
    assert q.fail(session, job_id=job.id, internal_error="boom") is False
    assert session.get(db.Job, job.id).status is db.JobStatus.queued

    q.claim(session, worker="w1")
    assert q.fail(session, job_id=job.id, internal_error="boom") is True
    assert session.get(db.Job, job.id).status is db.JobStatus.failed


def test_non_retryable_failure_is_terminal_at_once(session, user):
    job, _ = q.enqueue(session, user_id=user.id, max_attempts=5)
    session.commit()
    q.claim(session, worker="w1")
    assert q.fail(session, job_id=job.id, retryable=False,
                  error_code="bad_media") is True
    assert session.get(db.Job, job.id).status is db.JobStatus.failed


def test_internal_error_is_kept_out_of_the_user_message(session, user):
    """Stack traces and server paths must never reach a browser."""
    job, _ = q.enqueue(session, user_id=user.id, max_attempts=1)
    session.commit()
    q.claim(session, worker="w1")
    q.fail(session, job_id=job.id,
           user_message="Processing failed.",
           internal_error="Traceback: /srv/app/main.py line 412 secret=abc")
    row = session.get(db.Job, job.id)
    assert "Traceback" not in (row.error_message or "")
    assert "/srv/app" not in (row.error_message or "")
    assert "Traceback" in row.internal_error


def test_terminal_job_cannot_be_resurrected(session, user):
    job, _ = q.enqueue(session, user_id=user.id)
    session.commit()
    q.claim(session, worker="w1")
    q.succeed(session, job_id=job.id)
    assert q.fail(session, job_id=job.id) is False
    assert q.heartbeat(session, job_id=job.id) is False
    assert session.get(db.Job, job.id).status is db.JobStatus.succeeded


# --------------------------------------------------------------------------- #
# stale recovery (the crashed-worker case)
# --------------------------------------------------------------------------- #

def test_stale_job_with_attempts_left_is_requeued(session, user):
    job, _ = q.enqueue(session, user_id=user.id, max_attempts=3)
    session.commit()
    q.claim(session, worker="dead-worker")
    job.heartbeat_at = db.utcnow() - q.STALE_AFTER - timedelta(minutes=1)
    session.commit()

    assert q.reconcile_stale(session)["requeued"] == 1
    assert session.get(db.Job, job.id).status is db.JobStatus.queued
    assert session.get(db.Job, job.id).claimed_by is None


def test_stale_job_out_of_attempts_reaches_a_durable_failure(session, user):
    """'We lost it' must never be a silent state the customer waits on."""
    job, _ = q.enqueue(session, user_id=user.id, max_attempts=1)
    session.commit()
    q.claim(session, worker="dead-worker")
    job.heartbeat_at = db.utcnow() - q.STALE_AFTER - timedelta(minutes=1)
    session.commit()

    assert q.reconcile_stale(session)["failed"] == 1
    row = session.get(db.Job, job.id)
    assert row.status is db.JobStatus.failed
    assert row.error_code == "worker_lost"
    assert row.error_message and "credits" in row.error_message.lower()


def test_healthy_running_job_is_left_alone(session, user):
    job, _ = q.enqueue(session, user_id=user.id)
    session.commit()
    q.claim(session, worker="w1")
    q.heartbeat(session, job_id=job.id)
    assert q.reconcile_stale(session)["scanned"] == 0
    assert session.get(db.Job, job.id).status is db.JobStatus.running


def test_job_survives_an_api_restart(session, user, tmp_path):
    """The durability claim, end to end: a new process with a new engine sees
    the in-flight job exactly as it was."""
    job, _ = q.enqueue(session, user_id=user.id)
    session.commit()
    q.claim(session, worker="w1")
    q.heartbeat(session, job_id=job.id, progress=42, stage="reframe")
    session.close()

    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'j.sqlite3'}",
                           future=True,
                           connect_args={"check_same_thread": False})
    fresh = sessionmaker(bind=engine, future=True)()
    row = fresh.get(db.Job, job.id)
    assert row.status is db.JobStatus.running
    assert row.progress == 42 and row.stage == "reframe"
    fresh.close()


# --------------------------------------------------------------------------- #
# credits interaction
# --------------------------------------------------------------------------- #

def test_failed_job_releases_its_reservation(session, user):
    """The commercial guarantee, at the queue boundary."""
    ent.grant_credits(session, user_id=user.id, credits=10, reason="beta")
    job, _ = q.enqueue(session, user_id=user.id, max_attempts=1)
    session.commit()
    ent.reserve(session, user_id=user.id, job_id=job.id, credits=5)
    session.commit()
    assert ent.balance(session, user.id) == 5

    q.claim(session, worker="w1")
    q.fail(session, job_id=job.id, internal_error="boom")
    ent.release_for_job(session, job_id=job.id)
    session.commit()

    assert ent.balance(session, user.id) == 10


# --------------------------------------------------------------------------- #
# metrics + kill switch
# --------------------------------------------------------------------------- #

def test_queue_metrics_report_depth_and_staleness(session, user):
    q.enqueue(session, user_id=user.id)
    q.enqueue(session, user_id=user.id)
    session.commit()
    m = q.queue_metrics(session)
    assert m["queueDepth"] == 2 and m["staleJobs"] == 0


def test_kill_switch_env_stops_intake(monkeypatch):
    monkeypatch.setenv("ACCEPT_NEW_JOBS", "false")
    assert q.accepting_jobs() is False
    monkeypatch.setenv("ACCEPT_NEW_JOBS", "true")
    assert q.accepting_jobs() is True


def test_redis_outage_does_not_block_intake(session, user):
    """Redis is a wake-up hint, not the source of truth. If it is down the job
    must still be created and findable by polling."""
    class Broken:
        def lpush(self, *a, **k):
            raise ConnectionError("redis down")

    job, created = q.enqueue(session, user_id=user.id, redis_client=Broken())
    session.commit()
    assert created and job.status is db.JobStatus.queued
    assert q.claim(session, worker="w1").id == job.id
