"""Launch posture: daily free credits, open-beta membership, tool locking.

FIRST-PARTY TEST. The launch puts strangers in front of the credit wallet, so
the properties that matter are: the daily allowance is once per day and never
bankable, an open-beta signup is approved exactly once with exactly the
welcome credits, a rejected applicant stays rejected, and the locked tools are
actually unreachable.
"""

import importlib
import os

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import db
import entitlements as ent
import approval_beta as beta


@pytest.fixture()
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("LAUNCH_DAILY_CREDITS", "10")
    importlib.reload(ent)
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'t.sqlite3'}",
                           future=True,
                           connect_args={"check_same_thread": False})
    db.Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False, future=True)()
    try:
        yield s
    finally:
        s.close()
    monkeypatch.delenv("LAUNCH_DAILY_CREDITS", raising=False)
    importlib.reload(ent)


@pytest.fixture()
def user(session):
    u = db.User(email="launch@example.test", email_normalised="launch@example.test",
                password_hash="x", status=db.UserStatus.active)
    session.add(u)
    session.flush()
    return u


# --------------------------------------------------------------------------- #
# daily free credits
# --------------------------------------------------------------------------- #

def test_daily_credits_top_up_to_allowance(session, user):
    ent.ensure_daily_credits(session, user.id)
    session.flush()
    assert ent.balance(session, user.id) == 10


def test_daily_credits_are_once_per_day_not_bankable(session, user):
    ent.ensure_daily_credits(session, user.id)
    ent.ensure_daily_credits(session, user.id)
    session.flush()
    assert ent.balance(session, user.id) == 10


def test_daily_credits_skip_a_funded_account(session, user):
    ent.grant_credits(session, user_id=user.id, credits=25, reason="admin")
    ent.ensure_daily_credits(session, user.id)
    session.flush()
    assert ent.balance(session, user.id) == 25


def test_daily_credits_top_up_only_the_shortfall(session, user):
    ent.grant_credits(session, user_id=user.id, credits=7, reason="admin")
    ent.ensure_daily_credits(session, user.id)
    session.flush()
    assert ent.balance(session, user.id) == 10


def test_reserve_grants_the_daily_allowance_to_a_fresh_account(session, user):
    job = db.Job(id="job-launch-1", user_id=user.id, status=db.JobStatus.queued)
    session.add(job)
    session.flush()
    ent.reserve(session, user_id=user.id, job_id="job-launch-1", credits=3)
    session.flush()
    # 10 daily - 3 held
    assert ent.balance(session, user.id) == 7


# --------------------------------------------------------------------------- #
# open beta membership
# --------------------------------------------------------------------------- #

def test_ensure_member_approves_and_grants_welcome_once(session, user, monkeypatch):
    # open_beta() and enabled() read the environment at call time, so the flag
    # is a monkeypatch away — the module must NOT be reloaded: it defines
    # SQLAlchemy mapped classes, and a reload re-defines their tables.
    monkeypatch.setenv("APPROVAL_BETA_ENABLED", "true")
    monkeypatch.setenv("LAUNCH_OPEN_BETA", "true")
    beta.ensure_member(session, user)
    beta.ensure_member(session, user)
    session.flush()
    row = beta.application(session, user.id)
    assert row is not None and row.status == "approved"
    # 30 welcome once; daily credits are a separate mechanism
    assert ent.balance(session, user.id) == 30


def test_ensure_member_never_resurrects_a_rejected_application(session, user, monkeypatch):
    monkeypatch.setenv("APPROVAL_BETA_ENABLED", "true")
    monkeypatch.setenv("LAUNCH_OPEN_BETA", "true")
    session.add(beta.BetaApplication(user_id=user.id, name="R",
                                     intended_use="test", status="rejected",
                                     counted=False))
    session.flush()
    beta.ensure_member(session, user)
    session.flush()
    assert beta.application(session, user.id).status == "rejected"


def test_require_generation_auto_approves_pending_under_open_beta(session, user, monkeypatch):
    monkeypatch.setenv("APPROVAL_BETA_ENABLED", "true")
    monkeypatch.setenv("LAUNCH_OPEN_BETA", "true")
    session.add(beta.BetaControl(id=1, completed=0, registration_open=True,
                                 generation_enabled=True))
    job = db.Job(id="job-launch-2", user_id=user.id, status=db.JobStatus.queued)
    session.add(job)
    session.flush()
    # reserve() walks the production chain: require_generation auto-approves,
    # the daily allowance lands, and the job's hold is taken against it.
    ent.reserve(session, user_id=user.id, job_id="job-launch-2", credits=2)
    session.commit()
    beta.require_generation(session, user.id, job_id="job-launch-2")
    assert beta.application(session, user.id).status == "approved"


# --------------------------------------------------------------------------- #
# tool lock
# --------------------------------------------------------------------------- #

def test_faceless_only_lock_removes_submission_routes(monkeypatch):
    monkeypatch.setenv("LAUNCH_FACELESS_ONLY", "true")
    import product_config
    locked = importlib.reload(product_config)
    try:
        for route in ("POST /api/process", "POST /api/uploads",
                      "POST /api/ranking/generate"):
            assert route not in locked.BETA_ALLOWED_ROUTES
        for route in ("POST /api/faceless/generate", "GET /api/clips",
                      "GET  /api/auth/me"):
            assert route in locked.BETA_ALLOWED_ROUTES
        flags = locked.launch_flags()
        assert flags["facelessOnly"] is True
    finally:
        monkeypatch.delenv("LAUNCH_FACELESS_ONLY", raising=False)
        importlib.reload(product_config)

