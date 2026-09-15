"""A delivered, paid-for export is never a hold, and never rejectable into a
stranded charge.

FIRST-PARTY TEST.

With vision off every export carries needsSceneReview=true. With holds off
(BETA_HOLD_FLAGGED_EXPORTS=false) the owner downloads it and the charge is
committed when the render succeeds. That flag is then quality information,
not a commercial hold:

    holds OFF + flagged + committed   delivered_unchecked  not queued, not rejectable
    holds OFF + flagged + reserved    needs_review         unchanged rules
    holds ON  + flagged               needs_review         unchanged rules

The owner-facing state is untouched; only the operator surface sees the money.
"""

import pytest

import export_gate
import export_settlement
from test_api_beta_integration import _admin, _signup, env  # noqa: F401
from test_export_settlement import (FLAGGED, _balance, _clip_id, _operator,
                                    _rendered_job, _reservation, _settle)


@pytest.fixture()
def holds_off(monkeypatch):
    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "false")


def _delivered(env, email):
    """A vision-off export as production makes it today: flagged, rendered,
    settled at success with holds off."""
    _admin(env)
    client = _signup(env, email, credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    opening = _balance(env, user_id)
    job_id = _rendered_job(env, user_id, dict(FLAGGED, unresolvedScenes=[
        {"beat": 1, "shot": 1}, {"beat": 1, "shot": 2}]), credits=5)
    _settle(env, job_id)
    return client, user_id, job_id, _clip_id(env, job_id), opening


def _commercial_state(env, clip_id):
    from db import Asset
    with env["Maker"]() as session:
        return export_settlement.commercial_state(session, session.get(Asset, clip_id))


# (a) vision-off successful export ------------------------------------------ #

def test_a_vision_off_export_is_delivered_and_charged_as_before(env, holds_off):
    client, user_id, job_id, clip_id, opening = _delivered(env, "voff@example.com")
    assert _reservation(env, job_id) == "committed"
    assert _balance(env, user_id) == opening - 5
    body = next(c for c in client.get("/api/clips").json()["clips"] if c["id"] == clip_id)
    assert body["state"] == "needs_review", "the owner-facing state is unchanged"
    assert body["held"] is False and body["downloadPath"]
    assert client.get(f"/api/clips/{clip_id}/download").status_code == 200


# (b) needsSceneReview + committed reservation ------------------------------- #

def test_a_delivered_charged_export_is_not_an_actionable_hold(env, holds_off):
    _client, _user, _job, clip_id, _ = _delivered(env, "dq@example.com")
    assert _commercial_state(env, clip_id) == export_gate.DELIVERED_UNCHECKED
    operator = _operator(env)
    queue = operator.get("/api/admin/clips/held").json()
    assert clip_id not in [row["id"] for row in queue["clips"]]
    assert queue["deliveredUnchecked"] == 1
    detail = operator.get(f"/api/admin/clips/{clip_id}/review").json()
    assert detail["clip"]["state"] == "delivered_unchecked"
    assert detail["clip"]["reservation"] == "committed"


# (c) cannot be rejected into a stranded charge ------------------------------ #

def test_a_delivered_export_cannot_be_rejected_into_a_stranded_charge(env, holds_off):
    client, user_id, job_id, clip_id, opening = _delivered(env, "strand@example.com")
    reply = _operator(env).post(f"/api/admin/clips/{clip_id}/reject", json={"note": "bad footage"})
    assert reply.status_code == 409
    assert reply.json()["error"]["code"] == "delivered_and_charged"
    # Nothing moved: still charged once, still the owner's, not marked rejected.
    assert _reservation(env, job_id) == "committed"
    assert _balance(env, user_id) == opening - 5
    assert _commercial_state(env, clip_id) == export_gate.DELIVERED_UNCHECKED
    assert client.get(f"/api/clips/{clip_id}/download").status_code == 200


def test_releasing_a_delivered_export_marks_it_reviewed_without_charging_again(env, holds_off):
    _client, user_id, job_id, clip_id, opening = _delivered(env, "rel@example.com")
    reply = _operator(env).post(f"/api/admin/clips/{clip_id}/release",
                                json={"note": "checked", "force": True})
    assert reply.status_code == 200
    assert reply.json()["clip"]["state"] == "released"
    assert _reservation(env, job_id) == "committed"
    assert _balance(env, user_id) == opening - 5


# (d) genuine holds keep the existing rules ---------------------------------- #

def test_a_genuinely_held_export_is_queued_and_rejectable(env, monkeypatch):
    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "true")
    _admin(env)
    client = _signup(env, "heldok@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    opening = _balance(env, user_id)
    job_id = _rendered_job(env, user_id, FLAGGED, credits=5)
    _settle(env, job_id)
    clip_id = _clip_id(env, job_id)
    assert _reservation(env, job_id) == "held"
    operator = _operator(env)
    queue = operator.get("/api/admin/clips/held").json()
    assert clip_id in [row["id"] for row in queue["clips"]] and queue["deliveredUnchecked"] == 0
    assert _commercial_state(env, clip_id) == export_gate.NEEDS_REVIEW
    reply = operator.post(f"/api/admin/clips/{clip_id}/reject", json={"note": "wrong footage"})
    assert reply.status_code == 200 and reply.json()["settlement"]["refunded"] is True
    assert _balance(env, user_id) == opening


def test_holds_off_but_still_only_reserved_keeps_the_existing_rules(env, monkeypatch):
    """Paid for? No - reserved during an earlier holds-on period. Not delivered-
    and-charged, so it stays an actionable hold and rejecting refunds it."""
    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "true")
    _admin(env)
    client = _signup(env, "mixed@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    opening = _balance(env, user_id)
    job_id = _rendered_job(env, user_id, FLAGGED, credits=5)
    _settle(env, job_id)                            # deferred while holds were on
    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "false")
    clip_id = _clip_id(env, job_id)
    assert _commercial_state(env, clip_id) == export_gate.NEEDS_REVIEW
    assert clip_id in [row["id"] for row in _operator(env).get("/api/admin/clips/held").json()["clips"]]
    reply = _operator(env).post(f"/api/admin/clips/{clip_id}/reject", json={"note": "no"})
    assert reply.status_code == 200 and reply.json()["settlement"]["refunded"] is True
    assert _balance(env, user_id) == opening


def test_with_holds_on_the_commercial_state_is_the_review_state(env, monkeypatch):
    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "true")
    _admin(env)
    client = _signup(env, "same@example.com", credits=100)
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    job_id = _rendered_job(env, user_id, FLAGGED)
    _settle(env, job_id)
    assert _commercial_state(env, _clip_id(env, job_id)) == export_gate.NEEDS_REVIEW
