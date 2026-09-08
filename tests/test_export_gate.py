"""An unconfirmed render is not a finished product.

FIRST-PARTY TEST.

A live job shipped a skateboarder for "bridge deck vibrating" and a welder for
"metal rods bending", with seven of eight shots flagged, and looked completely
finished. A finished-LOOKING video full of known mismatches costs more
confidence than an honest "this one needs a look" - the first teaches somebody
the tool cannot be trusted, the second teaches them it checks.

The gate is blunt on purpose and temporary on purpose. These tests pin the two
things that make it safe: an operator can always see what a customer cannot,
and nothing about it discards work.
"""

import secrets

import pytest

import export_gate


class _User:
    def __init__(self, admin=False, user_id="u1"):
        from db import UserRole
        self.id = user_id
        self.role = UserRole.admin if admin else UserRole.user


FLAGGED = {"title": "Why Bridges Sway", "needsSceneReview": True,
           "unresolvedScenes": [{"beat": 1}, {"beat": 2}, {"beat": 3}]}
CLEAN = {"title": "Why Bridges Sway", "needsSceneReview": False,
         "unresolvedScenes": []}


@pytest.fixture(autouse=True)
def gate_on(monkeypatch):
    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "true")


# --------------------------------------------------------------------------- #
# who is held, and who is not
# --------------------------------------------------------------------------- #

def test_a_flagged_export_is_held_from_its_owner():
    assert export_gate.held(FLAGGED, _User()) is True


def test_a_clean_export_is_never_held():
    assert export_gate.held(CLEAN, _User()) is False


def test_an_operator_always_sees_everything():
    """Holding flagged output from the person diagnosing flagged output would
    make the tool impossible to work on."""
    assert export_gate.held(FLAGGED, _User(admin=True)) is False


def test_an_export_with_no_scene_information_is_not_held():
    """A clip job, or anything rendered before verification existed. Absence
    of a check is not evidence of a problem, and retroactively holding old
    work would misrepresent what was measured."""
    assert export_gate.held({"title": "old clip"}, _User()) is False
    assert export_gate.held(None, _User()) is False


def test_the_gate_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "false")
    assert export_gate.held(FLAGGED, _User()) is False


def test_the_gate_is_on_by_default(monkeypatch):
    """It exists because the flags are real."""
    monkeypatch.delenv("BETA_HOLD_FLAGGED_EXPORTS", raising=False)
    assert export_gate.enabled() is True


# --------------------------------------------------------------------------- #
# release
# --------------------------------------------------------------------------- #

def test_a_released_export_reaches_its_owner():
    released = export_gate.release(FLAGGED, _User(admin=True, user_id="admin-1"))
    assert export_gate.held(released, _User()) is False


def test_a_release_records_who_and_when():
    """Overriding an automated judgement must never be anonymous."""
    released = export_gate.release(FLAGGED, _User(admin=True, user_id="admin-1"))
    assert released["sceneReviewReleasedBy"] == "admin-1"
    assert released["sceneReviewReleasedAt"]


def test_a_release_keeps_the_evidence():
    """The flag is not erased. What was found stays findable afterwards."""
    released = export_gate.release(FLAGGED, _User(admin=True))
    assert released["needsSceneReview"] is True
    assert len(released["unresolvedScenes"]) == 3


def test_releasing_does_not_mutate_the_original():
    before = dict(FLAGGED)
    export_gate.release(FLAGGED, _User(admin=True))
    assert FLAGGED == before


# --------------------------------------------------------------------------- #
# what the owner is told
# --------------------------------------------------------------------------- #

def test_the_owner_is_told_how_many_scenes_not_which_model_said_what():
    """The count is honest and actionable. The per-scene detail is written for
    an operator reading a log and would only alarm somebody who cannot act."""
    message = export_gate.explain(FLAGGED)
    assert "3 scenes" in message
    assert "gemini" not in message.lower()
    assert "budget" not in message.lower()


def test_one_unconfirmed_scene_reads_as_one():
    assert export_gate.explain(
        {"unresolvedScenes": [{"beat": 1}]}).startswith("One scene")


def test_there_is_always_something_to_say():
    assert export_gate.explain({}) and export_gate.explain(None)


# --------------------------------------------------------------------------- #
# the API surface
# --------------------------------------------------------------------------- #

def test_a_held_clip_offers_no_paths_at_all():
    """An interface cannot render a download button that 409s if there is no
    URL to put on it."""
    import api_beta

    class _Clip:
        id, job_id, display_name = "c1", "j1", "x.mp4"
        size_bytes, duration_seconds = 10, 5.0
        expires_at = None
        meta = FLAGGED

    payload = api_beta._clip_json(_Clip(), _User())
    assert payload["held"] is True
    assert payload["previewPath"] is None
    assert payload["downloadPath"] is None
    assert payload["unresolvedSceneCount"] == 3
    assert payload["heldReason"]


def test_an_operator_gets_the_paths_for_the_same_clip():
    import api_beta

    class _Clip:
        id, job_id, display_name = "c1", "j1", "x.mp4"
        size_bytes, duration_seconds = 10, 5.0
        expires_at = None
        meta = FLAGGED

    payload = api_beta._clip_json(_Clip(), _User(admin=True))
    assert payload["held"] is False
    assert payload["downloadPath"] == "/api/clips/c1/download"
    # Still labelled. Visible is not the same as confirmed.
    assert payload["needsSceneReview"] is True


def test_the_bytes_are_gated_in_the_streamer_not_only_the_routes():
    """So a future caller cannot reach the file by a path that forgot the
    check."""
    import inspect

    import api_beta
    source = inspect.getsource(api_beta._stream_asset)
    assert "export_gate.held" in source
    # Before the retention and existence checks, so a held clip is reported as
    # held rather than as missing.
    assert source.index("export_gate.held") < source.index("retention window")


def test_both_download_and_preview_go_through_the_streamer():
    import inspect

    import api_beta
    for route in (api_beta.preview_clip, api_beta.download_clip):
        assert "_stream_asset" in inspect.getsource(route)


def test_the_release_route_is_admin_only_and_allow_listed():
    import inspect

    import api_beta
    import product_config
    source = inspect.getsource(api_beta.release_clip)
    assert "require_admin" in source and "require_csrf" in source
    assert "POST /api/admin/clips/{clip_id}/release" in product_config.BETA_ALLOWED_ROUTES
    assert "GET /api/admin/clips/held" in product_config.BETA_ALLOWED_ROUTES


def test_the_release_route_is_not_owner_scoped():
    """The whole point is that somebody other than the owner decides."""
    import inspect

    import api_beta
    assert "owned_clip" not in inspect.getsource(api_beta.release_clip)


def test_a_release_is_audited():
    import inspect

    import api_beta
    assert "accounts.audit" in inspect.getsource(api_beta.release_clip)


def test_the_hold_does_not_touch_credits_or_storage():
    """It gates DELIVERY. The job succeeded, the file is stored, nothing is
    thrown away - which is what makes the release a real remedy."""
    import inspect

    source = inspect.getsource(export_gate)
    for forbidden in ("entitlements", "release_for_job", "storage", "unlink"):
        assert forbidden not in source


# --------------------------------------------------------------------------- #
# over real HTTP, against the real app
# --------------------------------------------------------------------------- #

from test_api_beta_integration import (  # noqa: E402
    GOOD_PASSWORD, MP4, _admin, _signup, env)  # noqa: F401


def _stored_clip(env, user_id, meta):
    """One finished export belonging to a user, as the worker would leave it."""
    import storage
    from db import Asset, AssetKind, Job, JobKind, JobStatus

    with env["Maker"]() as session:
        job = Job(user_id=user_id, kind=JobKind.faceless,
                  status=JobStatus.succeeded, params={})
        session.add(job)
        session.flush()
        key = secrets.token_urlsafe(24)
        storage.backend().write_stream(key, iter([MP4]), "video/mp4")
        clip = Asset(user_id=user_id, job_id=job.id, kind=AssetKind.clip,
                     storage_key=key, display_name="short.mp4",
                     content_type="video/mp4", size_bytes=len(MP4),
                     duration_seconds=12.0, meta=meta)
        session.add(clip)
        session.commit()
        return clip.id


def test_a_beta_user_is_refused_the_bytes_of_a_flagged_export(env):
    """The one that matters. Everything else is presentation."""
    admin_id = _admin(env)
    client = _signup(env, "creator@example.com")
    me = client.get("/api/auth/me").json()
    clip_id = _stored_clip(env, me["user"]["id"], FLAGGED)

    for path in (f"/api/clips/{clip_id}/preview", f"/api/clips/{clip_id}/download"):
        reply = client.get(path)
        assert reply.status_code == 409, path
        assert reply.json()["error"]["code"] == export_gate.HELD_CODE
    assert admin_id


def test_a_clean_export_still_downloads(env):
    _admin(env)
    client = _signup(env, "creator2@example.com")
    me = client.get("/api/auth/me").json()
    clip_id = _stored_clip(env, me["user"]["id"], CLEAN)
    assert client.get(f"/api/clips/{clip_id}/download").status_code == 200


def test_the_listing_hides_the_paths_too(env):
    _admin(env)
    client = _signup(env, "creator3@example.com")
    me = client.get("/api/auth/me").json()
    _stored_clip(env, me["user"]["id"], FLAGGED)
    row = client.get("/api/clips").json()["clips"][0]
    assert row["held"] is True and row["downloadPath"] is None


def test_an_operator_releases_it_and_the_owner_can_then_download(env):
    """The remedy has to work, or the gate is just a wall."""
    from starlette.testclient import TestClient

    _admin(env)
    client = _signup(env, "creator4@example.com")
    me = client.get("/api/auth/me").json()
    clip_id = _stored_clip(env, me["user"]["id"], FLAGGED)
    assert client.get(f"/api/clips/{clip_id}/download").status_code == 409

    operator = TestClient(env["app"])
    reply = operator.post("/api/auth/login",
                          json={"email": "admin@example.com",
                                "password": GOOD_PASSWORD})
    operator.headers.update({"X-CSRF-Token": reply.json()["csrfToken"]})

    queue = operator.get("/api/admin/clips/held")
    assert queue.status_code == 200
    assert [row["id"] for row in queue.json()["clips"]] == [clip_id]

    # Refused while scenes are outstanding: releasing without looking would
    # make the gate a speed bump.
    blocked = operator.post(f"/api/admin/clips/{clip_id}/release", json={})
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "scenes_outstanding"

    for beat in (1, 2, 3):
        assert operator.post(
            f"/api/admin/clips/{clip_id}/scenes/{beat}/1/accept",
            json={"note": "looked at it, the shot is fine"}).status_code == 200

    assert operator.post(f"/api/admin/clips/{clip_id}/release",
                         json={}).status_code == 200
    assert client.get(f"/api/clips/{clip_id}/download").status_code == 200
    assert operator.get("/api/admin/clips/held").json()["clips"] == []


def test_a_beta_user_cannot_release_their_own_export(env):
    """Otherwise the gate is advisory."""
    _admin(env)
    client = _signup(env, "creator5@example.com")
    me = client.get("/api/auth/me").json()
    clip_id = _stored_clip(env, me["user"]["id"], FLAGGED)
    assert client.post(f"/api/admin/clips/{clip_id}/release").status_code == 403
    assert client.get(f"/api/clips/{clip_id}/download").status_code == 409


def test_one_users_hold_is_not_another_users_business(env):
    """The release route is not owner-scoped, so it must still refuse a
    non-operator reaching for somebody else's clip."""
    _admin(env)
    owner = _signup(env, "owner@example.com")
    other = _signup(env, "other@example.com")
    clip_id = _stored_clip(env, owner.get("/api/auth/me").json()["user"]["id"],
                           FLAGGED)
    assert other.post(f"/api/admin/clips/{clip_id}/release").status_code == 403
    assert other.get(f"/api/clips/{clip_id}/download").status_code == 404
