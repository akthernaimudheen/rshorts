"""Every way the bytes of a held export could reach its owner.

FIRST-PARTY TEST.

A gate with one hole is not a gate. This enumerates the routes the app
actually mounts rather than the ones I remember writing, so a future route
that serves an asset fails here instead of in production.
"""

import json
import secrets

import pytest
from starlette.testclient import TestClient

import export_gate
from test_api_beta_integration import (  # noqa: F401
    GOOD_PASSWORD, MP4, _admin, _signup, env)

FLAGGED = {"title": "Held", "needsSceneReview": True,
           "unresolvedScenes": [{"beat": 1, "shot": 1}],
           "attribution": [{"beat": 1, "shot": 1, "provider": "pexels",
                            "author": "A Person", "license": "Pexels License",
                            "asset_id": "1", "needsReview": True,
                            "verificationStatus": "unverified_budget_exhausted",
                            "verification": {"detail": "a skateboarder"}}]}


@pytest.fixture(autouse=True)
def gate_on(monkeypatch):
    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "true")


def _held_clip(env, user_id):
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
                     storage_key=key, display_name="held.mp4",
                     content_type="video/mp4", size_bytes=len(MP4),
                     duration_seconds=9.0, meta=json.loads(json.dumps(FLAGGED)))
        session.add(clip)
        session.commit()
        return clip.id, key, job.id


def test_no_mounted_route_serves_a_held_asset_to_its_owner(env):
    """Enumerated from the app, not from memory.

    Every GET route whose path names a clip or an asset is exercised against a
    held export. A new one that streams bytes without consulting the gate
    fails here.
    """
    _admin(env)
    client = _signup(env, "sweep@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip_id, storage_key, job_id = _held_clip(env, user_id)

    candidates = []
    for route in env["app"].routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", set()) or set()
        if "GET" not in methods or "{" not in path:
            continue
        if not any(word in path for word in ("clip", "asset", "download",
                                             "preview", "file")):
            continue
        if path.startswith("/api/admin"):
            continue          # operators are exempt by design
        candidates.append(path.replace("{clip_id}", clip_id)
                              .replace("{asset_id}", clip_id)
                              .replace("{job_id}", job_id))

    assert candidates, "the sweep found no routes to check"
    for url in candidates:
        reply = client.get(url)
        assert reply.status_code != 200 or b"ftyp" not in reply.content, (
            f"{url} served the bytes of a held export")


def test_the_storage_key_is_never_in_an_owner_facing_payload(env):
    """A key would be a way to ask for the object directly, and it is the one
    field that makes the private-storage boundary meaningless."""
    _admin(env)
    client = _signup(env, "key@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip_id, storage_key, job_id = _held_clip(env, user_id)

    for url in ("/api/clips", f"/api/status/{job_id}"):
        body = client.get(url).text
        assert storage_key not in body, url


def test_a_held_export_is_not_downloadable_through_the_job_status_payload(env):
    _admin(env)
    client = _signup(env, "status@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip_id, _key, job_id = _held_clip(env, user_id)
    payload = client.get(f"/api/status/{job_id}").json()
    for clip in payload.get("clips", []):
        assert clip["held"] is True
        assert clip["downloadPath"] is None and clip["previewPath"] is None


def test_another_user_gets_a_not_found_not_a_hold(env):
    """Owner-scoping comes first: a stranger must not learn that a clip
    exists, let alone that it is under review."""
    _admin(env)
    owner = _signup(env, "owner2@example.com")
    other = _signup(env, "other2@example.com")
    clip_id, _key, _job = _held_clip(
        env, owner.get("/api/auth/me").json()["user"]["id"])
    assert other.get(f"/api/clips/{clip_id}/download").status_code == 404
    assert other.get(f"/api/clips/{clip_id}/preview").status_code == 404


def test_an_anonymous_caller_gets_nothing(env):
    _admin(env)
    owner = _signup(env, "owner3@example.com")
    clip_id, _key, _job = _held_clip(
        env, owner.get("/api/auth/me").json()["user"]["id"])
    anon = TestClient(env["app"])
    for suffix in ("download", "preview"):
        assert anon.get(f"/api/clips/{clip_id}/{suffix}").status_code in (401, 403)


def test_the_admin_review_routes_refuse_a_non_admin(env):
    _admin(env)
    client = _signup(env, "notadmin@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip_id, _key, _job = _held_clip(env, user_id)
    assert client.get(f"/api/admin/clips/{clip_id}/review").status_code == 403
    assert client.get("/api/admin/clips/held").status_code == 403
    for suffix, body in (("release", {}), ("reject", {"note": "x"}),
                         ("rerender", {}),
                         ("scenes/1/1/accept", {"note": "x"}),
                         ("scenes/1/1/replace", {"query": "x y"})):
        assert client.post(f"/api/admin/clips/{clip_id}/{suffix}",
                           json=body).status_code == 403


def test_every_admin_review_route_is_allow_listed():
    """An unlisted route is refused by the beta gate in production but green
    in tests, which is the worst of both."""
    import app as app_module
    import product_config

    for route in app_module.app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/admin/clips"):
            continue
        for method in (getattr(route, "methods", set()) or set()) - {"HEAD",
                                                                     "OPTIONS"}:
            assert f"{method} {path}" in product_config.BETA_ALLOWED_ROUTES, path


@pytest.mark.parametrize("state,downloadable", [
    (export_gate.VERIFIED, True),
    (export_gate.NEEDS_REVIEW, False),
    (export_gate.RELEASED, True),
    (export_gate.REJECTED, False),
])
def test_each_product_state_delivers_or_does_not(state, downloadable):
    """The whole point of naming them: one table, four rows, no inference."""
    meta = {"needsSceneReview": state == export_gate.NEEDS_REVIEW}
    if state == export_gate.RELEASED:
        meta = {"needsSceneReview": True, export_gate.RELEASED_AT: "now"}
    if state == export_gate.REJECTED:
        meta = {"needsSceneReview": True, export_gate.REJECTED_AT: "now"}
    assert export_gate.state(meta) == state
    assert export_gate.deliverable(meta) is downloadable
