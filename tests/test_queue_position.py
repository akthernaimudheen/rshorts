"""Queue position: the one fact a waiting user needs.

FIRST-PARTY TEST.

MAX_CONCURRENT_JOBS is 1 on this host, so a user who submits while somebody
else is rendering waits several minutes with no explanation. A spinner with no
position reads as a broken site, and the support message it produces is
indistinguishable from a real outage.

The count deliberately spans tenants, because the constraint does. What must
NOT cross the boundary is anything beyond a count.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from starlette.testclient import TestClient

import accounts
import api_beta
import api_deps
import api_security
import db as dbmod
import storage

GOOD_PASSWORD = "correct-horse-battery-staple"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    api_security.reset_rate_limits_for_tests()
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'q.sqlite3'}",
                           future=True,
                           connect_args={"check_same_thread": False})
    dbmod.Base.metadata.create_all(engine)
    Maker = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    storage.reset_backend_for_tests(
        storage.LocalFilesystemBackend(root=str(tmp_path / "s")))
    import app as app_module

    def override_db():
        s = Maker()
        try:
            yield s
        finally:
            s.close()

    app_module.app.dependency_overrides[api_deps.get_db] = override_db
    try:
        yield {"app": app_module.app, "Maker": Maker}
    finally:
        app_module.app.dependency_overrides.clear()
        storage.reset_backend_for_tests(None)


def _signup(env, email):
    """Create an active user and sign in.

    The account is made directly rather than through /api/auth/register: that
    endpoint no longer returns a verification token (deliberately — it used to
    hand one back in the response body), and refuses password registration
    outright while the approval beta is on.
    """
    with env["Maker"]() as s:
        user = dbmod.User(email=email, email_normalised=email,
                          password_hash=accounts.hash_password(GOOD_PASSWORD),
                          status=dbmod.UserStatus.active,
                          email_verified_at=dbmod.utcnow())
        s.add(user)
        s.commit()
        user_id = user.id

    c = TestClient(env["app"])
    login = c.post("/api/auth/login", json={"email": email,
                                            "password": GOOD_PASSWORD})
    assert login.status_code == 200, login.text
    c.headers.update({"X-CSRF-Token": login.json()["csrfToken"]})
    return c, user_id


def _job(session, user_id, *, status, minutes_ago):
    from datetime import timedelta
    job = dbmod.Job(user_id=user_id, kind=dbmod.JobKind.clip, status=status,
                    params={}, created_at=dbmod.utcnow() - timedelta(minutes=minutes_ago))
    session.add(job)
    session.flush()
    return job


# --------------------------------------------------------------------------- #
# the computation
# --------------------------------------------------------------------------- #

def test_only_job_in_the_queue_is_first(env):
    _, uid = _signup(env, "a@example.com")
    with env["Maker"]() as s:
        job = _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=1)
        s.commit()
        assert api_beta.queue_position(s, job) == 1


def test_position_counts_older_queued_jobs(env):
    _, uid = _signup(env, "a@example.com")
    with env["Maker"]() as s:
        _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=5)
        _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=4)
        mine = _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=1)
        s.commit()
        assert api_beta.queue_position(s, mine) == 3


def test_a_running_job_counts_as_ahead(env):
    """The running job holds the only slot, so it is genuinely in front."""
    _, uid = _signup(env, "a@example.com")
    with env["Maker"]() as s:
        _job(s, uid, status=dbmod.JobStatus.running, minutes_ago=2)
        mine = _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=1)
        s.commit()
        assert api_beta.queue_position(s, mine) == 2


def test_a_running_job_created_later_still_counts(env):
    """Ordering does not apply to work already in progress — it has the slot
    regardless of when it was created."""
    _, uid = _signup(env, "a@example.com")
    with env["Maker"]() as s:
        mine = _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=9)
        _job(s, uid, status=dbmod.JobStatus.running, minutes_ago=1)
        s.commit()
        assert api_beta.queue_position(s, mine) == 2


def test_newer_queued_jobs_do_not_count(env):
    _, uid = _signup(env, "a@example.com")
    with env["Maker"]() as s:
        mine = _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=5)
        _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=1)
        s.commit()
        assert api_beta.queue_position(s, mine) == 1


@pytest.mark.parametrize("status", [dbmod.JobStatus.succeeded,
                                    dbmod.JobStatus.failed,
                                    dbmod.JobStatus.cancelled,
                                    dbmod.JobStatus.running])
def test_position_is_none_once_not_waiting(env, status):
    """None rather than 0, so the client can distinguish 'not queued' from
    'next up' instead of having to interpret a zero."""
    _, uid = _signup(env, "a@example.com")
    with env["Maker"]() as s:
        job = _job(s, uid, status=status, minutes_ago=1)
        s.commit()
        assert api_beta.queue_position(s, job) is None


def test_finished_jobs_never_block_the_queue(env):
    _, uid = _signup(env, "a@example.com")
    with env["Maker"]() as s:
        for st in (dbmod.JobStatus.succeeded, dbmod.JobStatus.failed,
                   dbmod.JobStatus.cancelled):
            _job(s, uid, status=st, minutes_ago=10)
        mine = _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=1)
        s.commit()
        assert api_beta.queue_position(s, mine) == 1


# --------------------------------------------------------------------------- #
# tenancy
# --------------------------------------------------------------------------- #

def test_another_tenants_job_counts_toward_position(env):
    """Concurrency is global. A user waiting behind somebody else's render is
    waiting whether or not the API admits it, and a position that ignored
    other tenants would be a lie that reads as a stuck job."""
    _, mine_id = _signup(env, "mine@example.com")
    _, other_id = _signup(env, "other@example.com")
    with env["Maker"]() as s:
        _job(s, other_id, status=dbmod.JobStatus.running, minutes_ago=3)
        _job(s, other_id, status=dbmod.JobStatus.queued, minutes_ago=2)
        mine = _job(s, mine_id, status=dbmod.JobStatus.queued, minutes_ago=1)
        s.commit()
        assert api_beta.queue_position(s, mine) == 3


def test_only_a_count_crosses_the_tenant_boundary(env):
    """A number is all that may leak. No id, email, filename or job detail."""
    mine, mine_id = _signup(env, "mine@example.com")
    _, other_id = _signup(env, "other@example.com")
    with env["Maker"]() as s:
        _job(s, other_id, status=dbmod.JobStatus.running, minutes_ago=3)
        job = _job(s, mine_id, status=dbmod.JobStatus.queued, minutes_ago=1)
        s.commit()
        job_id = job.id

    body = mine.get(f"/api/status/{job_id}")
    assert body.status_code == 200
    assert body.json()["job"]["queuePosition"] == 2
    text = body.text
    assert other_id not in text
    assert "other@example.com" not in text


# --------------------------------------------------------------------------- #
# API surface
# --------------------------------------------------------------------------- #

def test_status_endpoint_reports_position(env):
    client, uid = _signup(env, "a@example.com")
    with env["Maker"]() as s:
        _job(s, uid, status=dbmod.JobStatus.running, minutes_ago=2)
        job = _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=1)
        s.commit()
        job_id = job.id

    assert client.get(f"/api/status/{job_id}").json()["job"]["queuePosition"] == 2


def test_job_list_reports_position(env):
    client, uid = _signup(env, "a@example.com")
    with env["Maker"]() as s:
        _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=2)
        _job(s, uid, status=dbmod.JobStatus.queued, minutes_ago=1)
        s.commit()

    jobs = client.get("/api/jobs").json()["jobs"]
    positions = sorted(j["queuePosition"] for j in jobs)
    assert positions == [1, 2]


def test_finished_job_reports_null_position_over_http(env):
    client, uid = _signup(env, "a@example.com")
    with env["Maker"]() as s:
        job = _job(s, uid, status=dbmod.JobStatus.succeeded, minutes_ago=1)
        s.commit()
        job_id = job.id

    assert client.get(f"/api/status/{job_id}").json()["job"]["queuePosition"] is None
