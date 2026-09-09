"""A creator taking their own held export.

FIRST-PARTY TEST.

With one operator and no review queue, a held video sat still. So an approved
account can now decide for itself.

What the owner asked for was "no restriction". What is built is narrower than
that on purpose, and these tests are the difference:

  * NOT admin role for everyone. The admin surface lists every account's held
    clips and every diagnostic behind them, and also grants credits, edits
    accounts and opens registration. Handing that to each beta member to solve
    a release button would be a far larger giveaway than the problem.
  * ONE scoped capability: the caller's own clip, released by the caller,
    audited, settled through the identical code path, and stamped so the
    record still says nobody checked those scenes.

A creator may decide to publish an unverified video. Nobody gets to decide it
was verified.
"""

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from starlette.testclient import TestClient

import accounts
import api_deps
import api_security
import db as dbmod
import export_gate
import recovery_mail
import storage
from db import Asset, AssetKind, CreditReservation, Job, JobKind, JobStatus

GOOD_PASSWORD = "correct-horse-battery-staple"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("APPROVAL_BETA_ENABLED", "false")
    api_security.reset_rate_limits_for_tests()
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'r.sqlite3'}",
                           future=True,
                           connect_args={"check_same_thread": False})
    dbmod.Base.metadata.create_all(engine)
    Maker = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    storage.reset_backend_for_tests(
        storage.LocalFilesystemBackend(root=str(tmp_path / "store")))

    import app as app_module

    def override_db():
        session = Maker()
        try:
            yield session
        finally:
            session.close()

    app_module.app.dependency_overrides[api_deps.get_db] = override_db
    try:
        yield {"Maker": Maker, "app": app_module.app}
    finally:
        app_module.app.dependency_overrides.clear()
        storage.reset_backend_for_tests(None)


def _signup(env, email, credits=100):
    with env["Maker"]() as session:
        _, code = accounts.create_invitation(session, email=email,
                                             initial_credits=credits)
        session.commit()
    client = TestClient(env["app"])
    assert client.post("/api/auth/register", json={
        "email": email, "password": GOOD_PASSWORD,
        "invitation_code": code}).status_code == 200
    token = recovery_mail.test_outbox[(email, "verify")]
    client.post("/api/auth/verify-email", json={"token": token})
    reply = client.post("/api/auth/login",
                        json={"email": email, "password": GOOD_PASSWORD})
    client.headers.update({"X-CSRF-Token": reply.json()["csrfToken"]})
    with env["Maker"]() as session:
        from db import User
        user = session.execute(
            select(User).where(User.email == email)).scalar_one()
    return client, user.id


def _held_clip(env, user_id, unverified=3, credits=6):
    """A finished render waiting on a review, with credits held against it."""
    with env["Maker"]() as session:
        job = Job(user_id=user_id, kind=JobKind.faceless,
                  status=JobStatus.succeeded, params={"beats": 5})
        session.add(job)
        session.flush()
        session.add(CreditReservation(user_id=user_id, job_id=job.id,
                                      credits=credits))
        clip = Asset(user_id=user_id, job_id=job.id, kind=AssetKind.clip,
                     display_name="short.mp4", storage_key="k", content_type="video/mp4", size_bytes=1,
                     meta={
                         "needsSceneReview": True,
                         "title": "A held short",
                         "unresolvedScenes": [
                             {"beat": i, "shot": 1, "state": "uninspected",
                              "reason": "budget_exhausted",
                              "status": "unverified_budget_exhausted",
                              "explanation": "budget spent"}
                             for i in range(1, unverified + 1)],
                     })
        session.add(clip)
        session.commit()
        return clip.id, job.id


# --------------------------------------------------------------------------- #
# it works, for the owner
# --------------------------------------------------------------------------- #

def test_an_owner_can_take_their_own_held_export(env):
    client, user_id = _signup(env, "owner@example.com")
    clip_id, _job = _held_clip(env, user_id)

    reply = client.post(f"/api/clips/{clip_id}/release", json={})
    assert reply.status_code == 200, reply.text
    assert reply.json()["unverifiedScenes"] == 3

    with env["Maker"]() as session:
        clip = session.get(Asset, clip_id)
    assert export_gate.state(clip.meta) == export_gate.RELEASED


def test_taking_it_charges_the_held_credits_once(env):
    client, user_id = _signup(env, "charged@example.com")
    clip_id, job_id = _held_clip(env, user_id, credits=6)

    with env["Maker"]() as session:
        before = session.execute(select(CreditReservation).where(
            CreditReservation.job_id == job_id)).scalar_one()
        assert before.status.value == "held"

    assert client.post(f"/api/clips/{clip_id}/release",
                       json={}).status_code == 200
    with env["Maker"]() as session:
        after = session.execute(select(CreditReservation).where(
            CreditReservation.job_id == job_id)).scalar_one()
    assert after.status.value == "committed"


def test_taking_it_twice_charges_once(env):
    """The same settlement path as the operator route, so the same idempotency
    holds. A double-clicked button must not bill twice."""
    client, user_id = _signup(env, "twice@example.com")
    clip_id, job_id = _held_clip(env, user_id)

    first = client.post(f"/api/clips/{clip_id}/release", json={})
    second = client.post(f"/api/clips/{clip_id}/release", json={})
    assert first.status_code == 200
    assert second.status_code == 409, second.text

    with env["Maker"]() as session:
        rows = session.execute(select(CreditReservation).where(
            CreditReservation.job_id == job_id)).scalars().all()
    assert len(rows) == 1
    assert rows[0].status.value == "committed"


def test_the_record_still_says_nobody_checked_those_scenes(env):
    """A creator may decide to publish an unverified video. Nobody gets to
    decide it was verified."""
    client, user_id = _signup(env, "record@example.com")
    clip_id, _job = _held_clip(env, user_id, unverified=4)
    client.post(f"/api/clips/{clip_id}/release", json={})

    with env["Maker"]() as session:
        clip = session.get(Asset, clip_id)
    assert clip.meta["selfReleased"] is True
    assert clip.meta["selfReleasedUnverifiedScenes"] == 4


def test_it_is_audited(env):
    client, user_id = _signup(env, "audit@example.com")
    clip_id, _job = _held_clip(env, user_id)
    client.post(f"/api/clips/{clip_id}/release", json={})

    from db import AuditEvent
    with env["Maker"]() as session:
        actions = {row.action for row
                   in session.execute(select(AuditEvent)).scalars()}
    assert "clip.self_released" in actions


# --------------------------------------------------------------------------- #
# and only for the owner, and only for a held clip
# --------------------------------------------------------------------------- #

def test_another_account_cannot_take_it(env):
    """The lookup is owner-scoped, so a stranger's request is a 404 rather
    than a decision. This is the line that makes the capability scoped rather
    than a general release power."""
    _owner_client, owner_id = _signup(env, "mine@example.com")
    clip_id, _job = _held_clip(env, owner_id)
    stranger, _ = _signup(env, "yours@example.com")

    assert stranger.post(f"/api/clips/{clip_id}/release",
                         json={}).status_code == 404


def test_an_anonymous_caller_cannot_take_it(env):
    _client, user_id = _signup(env, "anon@example.com")
    clip_id, _job = _held_clip(env, user_id)
    assert TestClient(env["app"]).post(
        f"/api/clips/{clip_id}/release", json={}).status_code in (401, 403)


def test_it_refuses_a_clip_that_is_not_held(env):
    client, user_id = _signup(env, "notheld@example.com")
    with env["Maker"]() as session:
        job = Job(user_id=user_id, kind=JobKind.faceless,
                  status=JobStatus.succeeded, params={})
        session.add(job)
        session.flush()
        clip = Asset(user_id=user_id, job_id=job.id, kind=AssetKind.clip,
                     display_name="ok.mp4", storage_key="k", content_type="video/mp4", size_bytes=1,
                     meta={"needsSceneReview": False})
        session.add(clip)
        session.commit()
        clip_id = clip.id
    reply = client.post(f"/api/clips/{clip_id}/release", json={})
    assert reply.status_code == 409


def test_it_requires_the_csrf_token(env):
    client, user_id = _signup(env, "csrf@example.com")
    clip_id, _job = _held_clip(env, user_id)
    client.headers.pop("X-CSRF-Token", None)
    assert client.post(f"/api/clips/{clip_id}/release",
                       json={}).status_code == 403


# --------------------------------------------------------------------------- #
# what was NOT handed over
# --------------------------------------------------------------------------- #

def test_a_creator_still_cannot_reach_the_operator_surface(env):
    """The narrow capability is the whole point. If taking your own video also
    let you read everyone else's held clips, their diagnostics, the credit
    ledger or the beta controls, this would be a much larger change wearing a
    release button's clothes."""
    client, user_id = _signup(env, "scoped@example.com")
    clip_id, _job = _held_clip(env, user_id)
    for method, path in (
        ("GET", "/api/admin/clips/held"),
        ("GET", f"/api/admin/clips/{clip_id}/review"),
        ("POST", f"/api/admin/clips/{clip_id}/release"),
        ("POST", f"/api/admin/clips/{clip_id}/reject"),
        ("GET", "/api/admin/users"),
        ("GET", "/api/admin/beta/overview"),
    ):
        reply = client.request(method, path, json={})
        assert reply.status_code in (403, 404), (method, path, reply.status_code)


def test_the_route_is_owner_scoped_in_the_source():
    """`owned_clip` and not `_admin_clip`, which is deliberately not
    owner-scoped because its whole purpose is that somebody else decides."""
    import inspect

    import api_beta
    source = inspect.getsource(api_beta.release_own_clip)
    assert "owned_clip(" in source
    assert "_admin_clip(" not in source
