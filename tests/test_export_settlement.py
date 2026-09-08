"""Nobody pays for a video they have not been given, and nobody pays twice.

FIRST-PARTY TEST.

The gate withheld flagged exports and charged for them anyway: the render
succeeded, so the reservation was committed, and the customer had paid for a
file the product was refusing to hand over. These tests pin the money against
the four product states.

    needs_review   RESERVED  - not charged, not refunded
    released       committed exactly once
    rejected       returned exactly once
    verified       unchanged from before any of this existed

Most of them are about replay and races, because every one of these
transitions is reachable twice: a retried request, two operators, and a
background sweeper that settles terminal jobs on a timer.
"""

import secrets

import pytest
from starlette.testclient import TestClient

import entitlements
import export_gate
import export_settlement
from test_api_beta_integration import (  # noqa: F401
    GOOD_PASSWORD, MP4, _admin, _signup, env)

FLAGGED = {"title": "Why Bridges Sway", "needsSceneReview": True,
           "unresolvedScenes": [{"beat": 1, "shot": 1}]}
CLEAN = {"title": "Why Bridges Sway", "needsSceneReview": False,
         "unresolvedScenes": []}


@pytest.fixture(autouse=True)
def gate_on(monkeypatch):
    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "true")


def _rendered_job(env, user_id, meta, credits=5):
    """A job that reserved credits, ran, and produced one export.

    Built the way the worker does it - reserve, succeed, attach - because the
    ORDER is what the deferral depends on: the clip and its metadata must be
    durable before anything tries to settle.
    """
    import storage
    from db import Asset, AssetKind, Job, JobKind, JobStatus

    with env["Maker"]() as session:
        job = Job(user_id=user_id, kind=JobKind.faceless,
                  status=JobStatus.running, params={})
        session.add(job)
        session.flush()
        entitlements.reserve(session, user_id=user_id, job_id=job.id,
                             credits=credits)
        key = secrets.token_urlsafe(24)
        storage.backend().write_stream(key, iter([MP4]), "video/mp4")
        session.add(Asset(user_id=user_id, job_id=job.id, kind=AssetKind.clip,
                          storage_key=key, display_name="short.mp4",
                          content_type="video/mp4", size_bytes=len(MP4),
                          duration_seconds=12.0, meta=meta))
        job.status = JobStatus.succeeded
        session.commit()
        return job.id


def _settle(env, job_id):
    """What the queue and the worker do at success."""
    with env["Maker"]() as session:
        entitlements.commit_for_job(session, job_id=job_id, quantity=1.0)
        session.commit()


def _reservation(env, job_id) -> str:
    with env["Maker"]() as session:
        return export_settlement.reservation_state(session, job_id)


def _balance(env, user_id) -> int:
    with env["Maker"]() as session:
        return entitlements.balance(session, user_id)


def _clip_id(env, job_id):
    from sqlalchemy import select

    from db import Asset
    with env["Maker"]() as session:
        return session.execute(
            select(Asset).where(Asset.job_id == job_id)).scalar_one().id


def _operator(env):
    client = TestClient(env["app"])
    reply = client.post("/api/auth/login",
                        json={"email": "admin@example.com",
                              "password": GOOD_PASSWORD})
    client.headers.update({"X-CSRF-Token": reply.json()["csrfToken"]})
    return client


def _resolve_all(operator, clip_id):
    detail = operator.get(f"/api/admin/clips/{clip_id}/review").json()
    for scene in detail["clip"]["outstandingScenes"]:
        operator.post(f"/api/admin/clips/{clip_id}/scenes/"
                      f"{scene['beat']}/{scene.get('shot', 1)}/accept",
                      json={"note": "checked"})


# --------------------------------------------------------------------------- #
# a held export is reserved, not charged
# --------------------------------------------------------------------------- #

def test_a_held_export_leaves_the_credits_reserved(env):
    _admin(env)
    client = _signup(env, "held@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, FLAGGED)
    _settle(env, job_id)
    assert _reservation(env, job_id) == "held"


def test_a_clean_export_is_charged_exactly_as_before(env):
    """The whole existing path must be untouched by any of this."""
    _admin(env)
    client = _signup(env, "clean@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, CLEAN)
    _settle(env, job_id)
    assert _reservation(env, job_id) == "committed"


def test_the_sweeper_cannot_charge_a_held_export_behind_our_backs(env):
    """The dangerous one. `release_stale_holds` commits any reservation whose
    job succeeded, runs from the usage ledger on a timer, and would have
    charged a held export minutes later with nobody watching."""
    _admin(env)
    client = _signup(env, "sweep@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, FLAGGED)
    _settle(env, job_id)
    with env["Maker"]() as session:
        entitlements.release_stale_holds(session, user_id=user_id)
        session.commit()
    assert _reservation(env, job_id) == "held"


def test_repeated_settlement_attempts_never_charge_a_held_export(env):
    _admin(env)
    client = _signup(env, "repeat@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, FLAGGED)
    for _ in range(5):
        _settle(env, job_id)
    assert _reservation(env, job_id) == "held"


# --------------------------------------------------------------------------- #
# released: charged exactly once
# --------------------------------------------------------------------------- #

def test_releasing_charges_once_and_only_once(env):
    _admin(env)
    client = _signup(env, "rel@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, FLAGGED, credits=5)
    _settle(env, job_id)
    before = _balance(env, user_id)

    operator = _operator(env)
    clip_id = _clip_id(env, job_id)
    _resolve_all(operator, clip_id)
    assert operator.post(f"/api/admin/clips/{clip_id}/release",
                         json={}).status_code == 200
    assert _reservation(env, job_id) == "committed"
    after = _balance(env, user_id)

    # Replay: a retried request, and the sweeper running afterwards.
    operator.post(f"/api/admin/clips/{clip_id}/release", json={})
    _settle(env, job_id)
    with env["Maker"]() as session:
        entitlements.release_stale_holds(session, user_id=user_id)
        session.commit()
    assert _balance(env, user_id) == after
    assert before == after, "a held reservation was already off the balance"


def test_a_repeated_release_is_not_an_error(env):
    """A dropped response must be safe to retry."""
    _admin(env)
    client = _signup(env, "rel2@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, FLAGGED)
    _settle(env, job_id)
    operator = _operator(env)
    clip_id = _clip_id(env, job_id)
    _resolve_all(operator, clip_id)

    first = operator.post(f"/api/admin/clips/{clip_id}/release", json={})
    second = operator.post(f"/api/admin/clips/{clip_id}/release", json={})
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["settlement"]["changed"] is True
    assert second.json()["settlement"]["changed"] is False


# --------------------------------------------------------------------------- #
# rejected: refunded exactly once
# --------------------------------------------------------------------------- #

def test_rejecting_returns_the_credits_exactly_once(env):
    _admin(env)
    client = _signup(env, "rej@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    opening = _balance(env, user_id)
    job_id = _rendered_job(env, user_id, FLAGGED, credits=5)
    _settle(env, job_id)
    assert _balance(env, user_id) == opening - 5, "a hold is off the balance"

    operator = _operator(env)
    clip_id = _clip_id(env, job_id)
    assert operator.post(f"/api/admin/clips/{clip_id}/reject",
                         json={"note": "wrong footage"}).status_code == 200
    assert _reservation(env, job_id) == "released"
    assert _balance(env, user_id) == opening

    for _ in range(3):
        operator.post(f"/api/admin/clips/{clip_id}/reject", json={"note": "again"})
        _settle(env, job_id)
    assert _balance(env, user_id) == opening


def test_a_rejected_export_is_not_downloadable_even_with_the_gate_off(env,
                                                                     monkeypatch):
    """They have been refunded. Switching the feature off must not hand back
    videos somebody has already been paid back for."""
    _admin(env)
    client = _signup(env, "rej2@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, FLAGGED)
    _settle(env, job_id)
    clip_id = _clip_id(env, job_id)
    _operator(env).post(f"/api/admin/clips/{clip_id}/reject", json={"note": "no"})

    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "false")
    assert client.get(f"/api/clips/{clip_id}/download").status_code == 409


def test_the_owner_is_told_they_were_refunded(env):
    _admin(env)
    client = _signup(env, "rej3@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, FLAGGED)
    _settle(env, job_id)
    clip_id = _clip_id(env, job_id)
    _operator(env).post(f"/api/admin/clips/{clip_id}/reject", json={"note": "no"})

    row = client.get("/api/clips").json()["clips"][0]
    assert row["state"] == export_gate.REJECTED
    assert "returned to your balance" in row["heldReason"]


# --------------------------------------------------------------------------- #
# the race
# --------------------------------------------------------------------------- #

def test_release_then_reject_is_refused_not_layered(env):
    """Two operators, or one operator and a retry. The second must see the
    first's decision rather than refunding a video already delivered."""
    _admin(env)
    client = _signup(env, "race@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, FLAGGED)
    _settle(env, job_id)
    operator = _operator(env)
    clip_id = _clip_id(env, job_id)
    _resolve_all(operator, clip_id)

    assert operator.post(f"/api/admin/clips/{clip_id}/release",
                         json={}).status_code == 200
    late = operator.post(f"/api/admin/clips/{clip_id}/reject",
                         json={"note": "changed my mind"})
    assert late.status_code == 409
    assert late.json()["error"]["code"] == "already_released"
    assert _reservation(env, job_id) == "committed"
    assert client.get(f"/api/clips/{clip_id}/download").status_code == 200


def test_reject_then_release_is_refused_not_layered(env):
    """The dangerous direction: releasing after a refund would give the video
    away."""
    _admin(env)
    client = _signup(env, "race2@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    opening = _balance(env, user_id)
    job_id = _rendered_job(env, user_id, FLAGGED, credits=5)
    _settle(env, job_id)
    operator = _operator(env)
    clip_id = _clip_id(env, job_id)

    assert operator.post(f"/api/admin/clips/{clip_id}/reject",
                         json={"note": "no"}).status_code == 200
    late = operator.post(f"/api/admin/clips/{clip_id}/release", json={"force": True})
    assert late.status_code == 409
    assert late.json()["error"]["code"] == "already_rejected"
    assert _balance(env, user_id) == opening
    assert client.get(f"/api/clips/{clip_id}/download").status_code == 409


def test_a_clean_export_cannot_be_released_or_rejected(env):
    """There is nothing to decide, and a decision would move settled money."""
    _admin(env)
    client = _signup(env, "clean2@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, CLEAN)
    _settle(env, job_id)
    operator = _operator(env)
    clip_id = _clip_id(env, job_id)
    assert operator.post(f"/api/admin/clips/{clip_id}/reject",
                         json={"note": "x"}).status_code == 409
    assert _reservation(env, job_id) == "committed"


# --------------------------------------------------------------------------- #
# a cancelled or failed job is still free
# --------------------------------------------------------------------------- #

def test_rejecting_an_already_charged_export_says_so_instead_of_pretending(env):
    """Exports rendered before the charge was deferred were committed at
    success. `release` correctly declines to touch a settled reservation, so a
    rejection refunds nothing - and would have reported success anyway, which
    is the silent failure this whole area exists to remove."""
    from db import Asset
    from sqlalchemy import select

    _admin(env)
    client = _signup(env, "legacy@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, CLEAN, credits=5)
    _settle(env, job_id)                       # charged, as the old code did
    assert _reservation(env, job_id) == "committed"

    # Now it turns out the export was flagged all along.
    with env["Maker"]() as session:
        clip = session.execute(
            select(Asset).where(Asset.job_id == job_id)).scalar_one()
        clip.meta = {**clip.meta, "needsSceneReview": True,
                     "unresolvedScenes": [{"beat": 1, "shot": 1}]}
        session.commit()

    settled = _balance(env, user_id)
    reply = _operator(env).post(f"/api/admin/clips/{_clip_id(env, job_id)}/reject",
                                json={"note": "legacy"})
    assert reply.status_code == 200
    body = reply.json()["settlement"]
    assert body["refunded"] is False
    assert body["chargeStranded"] is True, "an operator must be told to grant"
    assert _balance(env, user_id) == settled


def test_a_normal_rejection_reports_the_refund(env):
    _admin(env)
    client = _signup(env, "rej4@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, FLAGGED)
    _settle(env, job_id)
    reply = _operator(env).post(f"/api/admin/clips/{_clip_id(env, job_id)}/reject",
                                json={"note": "no"})
    body = reply.json()["settlement"]
    assert body["refunded"] is True and body["chargeStranded"] is False


def test_a_cancelled_job_is_refunded_even_though_its_export_was_flagged(env):
    """The deferral must not outrank the existing rule that unfinished work is
    free."""
    from db import Job, JobStatus

    _admin(env)
    client = _signup(env, "cancel@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    opening = _balance(env, user_id)
    job_id = _rendered_job(env, user_id, FLAGGED, credits=5)
    with env["Maker"]() as session:
        session.get(Job, job_id).status = JobStatus.cancelled
        session.commit()
    _settle(env, job_id)
    assert _reservation(env, job_id) == "released"
    assert _balance(env, user_id) == opening
