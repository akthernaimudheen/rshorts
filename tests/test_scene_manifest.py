"""tests/test_scene_manifest.py — Phase 6.1 Read-Only Scene Manifest & Inspection Tests.

Verifies:
1. authenticated owner can retrieve own manifest
2. unauthenticated request rejected (401)
3. non-owner receives safe 404
4. invalid clip ID safely rejected (404)
5. manifest correctly reflects stored shots
6. sceneId is deterministic "{beat}:{shot}"
7. provenance is correctly represented (VERIFIED_STOCK, VERIFIED_REAL_SOURCE, VERIFIED_AI, VERIFIED_PROCEDURAL, UNVERIFIED)
8. unresolved/fallback states are correctly represented
9. internal filesystem paths are not exposed
10. provider credentials/secrets are not exposed
11. feature flag disabled preserves existing behavior (returns 404)
12. scene preview route enforces ownership, containment, and returns cached media
13. graceful degradation when retained inputs are pruned/absent
"""

import json
import os
import secrets

import pytest
from starlette.testclient import TestClient

from db import Asset, AssetKind, Job, JobKind, JobStatus
import export_gate
import faceless_local
import render_inputs
import scene_review
import storage
from test_api_beta_integration import (  # noqa: F401
    GOOD_PASSWORD, MP4, _admin, _signup, env)

MUST_SHOW = {
    "subject": "solar eclipse sky",
    "action": "clouds passing over sun",
    "setting": "outdoor sky view",
    "relationship": "",
    "forbidden": ["solar panels", "sunglasses"]
}

MANIFEST_META = {
    "title": "Why Bridges Sway",
    "needsSceneReview": True,
    "unresolvedScenes": [
        {"beat": 1, "shot": 1, "query": "clouds passing sun", "status": "unverified_budget_exhausted"}
    ],
    "narration": ["Look up at the sky right now.", "The eclipse is starting."],
    "attribution": [
        {
            "beat": 1,
            "shot": 1,
            "query": "clouds passing sun",
            "provider": "pexels",
            "asset_id": "11111",
            "source_url": "https://pexels.com/video/11111",
            "verificationState": "uninspected",
            "verificationStatus": "unverified_budget_exhausted",
            "verificationReason": "budget_exhausted",
            "reviewReason": "uninspected: inspection budget spent",
            "forcedFallback": False,
            "rejectedBefore": 3,
            "needsReview": True,
            "mustShow": MUST_SHOW,
            "verification": {
                "detail": "internal model saw a skateboarder",
                "confidence": 0.42,
                "model": "gemini-3.1-flash-lite",
                "promptVersion": "v3.1"
            },
        },
        {
            "beat": 2,
            "shot": 1,
            "query": "dark eclipse sky",
            "provider": "pixabay",
            "asset_id": "22222",
            "source_url": "https://pixabay.com/video/22222",
            "verificationState": "verified",
            "verificationStatus": "verified",
            "needsReview": False,
            "mustShow": MUST_SHOW,
            "provenance_state": "VERIFIED_STOCK",
            "verification": {
                "detail": "clear view of dark eclipse sky",
                "confidence": 0.95,
                "model": "gemini-3.1-flash-lite"
            },
        },
        {
            "beat": 2,
            "shot": 2,
            "query": "cosmic typography card",
            "provider": "rshorts-generated",
            "asset_id": "gradient-2-2",
            "source_url": "",
            "verificationState": "VERIFIED_PROCEDURAL",
            "verificationStatus": "fallback_unverified",
            "forcedFallback": True,
            "needsReview": False,
            "provenance_state": "VERIFIED_PROCEDURAL",
        }
    ],
}


def _create_clip_with_retained_inputs(env, user_id, tmp_path, meta=None):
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
                     duration_seconds=10.5,
                     meta=json.loads(json.dumps(meta or MANIFEST_META)))
        session.add(clip)
        session.commit()
        session.expunge(clip)

    inputs_dir = str(tmp_path / "inputs")
    os.environ["RENDER_INPUTS_DIR"] = inputs_dir
    cache_dir = str(tmp_path / "cache")
    os.environ["STOCK_CACHE_DIR"] = cache_dir
    os.makedirs(cache_dir, exist_ok=True)

    # Put a real MP4 file in STOCK_CACHE for shot 2:1
    cached_shot_file = os.path.join(cache_dir, "footage_22222.mp4")
    with open(cached_shot_file, "wb") as f:
        f.write(MP4)

    place = render_inputs.directory(clip.job_id)
    os.makedirs(place, exist_ok=True)
    with open(os.path.join(place, "vo.wav"), "wb") as handle:
        handle.write(b"RIFF" + b"\x00" * 200)
    with open(os.path.join(place, "inputs.json"), "w", encoding="utf-8") as handle:
        json.dump({
            "jobId": clip.job_id,
            "script": {
                "title": "Why Bridges Sway",
                "story_context": "bridges",
                "beats": [
                    {"narration": "Look up at the sky right now.", "visual_query": "clouds passing sun"},
                    {"narration": "The eclipse is starting.", "visual_query": "dark eclipse sky"}
                ]
            },
            "durations": [4.5, 6.0],
            "shots": [
                {"path": "/tmp/deleted_temp_workdir/shot_0.mp4", "seconds": 4.5, "start": 0.0,
                 "provenance": {"beat": 1, "shot": 1}},
                {"path": cached_shot_file, "seconds": 3.0, "start": 1.0,
                 "provenance": {"beat": 2, "shot": 1}},
                {"path": "/tmp/deleted_temp_workdir/card_1.mp4", "seconds": 3.0, "start": 0.0,
                 "provenance": {"beat": 2, "shot": 2}}
            ]
        }, handle)

    return clip, cached_shot_file


# --------------------------------------------------------------------------- #
# Feature Flag Guard Tests
# --------------------------------------------------------------------------- #

def test_feature_flag_disabled_by_default_returns_404(env, tmp_path, monkeypatch):
    """When SCENE_LEVEL_EDITING_ENABLED is false, manifest returns safe 404."""
    monkeypatch.setenv("SCENE_LEVEL_EDITING_ENABLED", "false")
    client = _signup(env, "ff_off@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip, _ = _create_clip_with_retained_inputs(env, user_id, tmp_path)

    res = client.get(f"/api/clips/{clip.id}/scenes")
    assert res.status_code == 404

    preview_res = client.get(f"/api/clips/{clip.id}/scenes/2/1/preview")
    assert preview_res.status_code == 404


# --------------------------------------------------------------------------- #
# Authorization & Ownership Tests
# --------------------------------------------------------------------------- #

def test_unauthenticated_request_is_rejected(env, tmp_path, monkeypatch):
    """Anonymous access must be rejected with 401."""
    monkeypatch.setenv("SCENE_LEVEL_EDITING_ENABLED", "true")
    client = _signup(env, "owner1@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip, _ = _create_clip_with_retained_inputs(env, user_id, tmp_path)

    anon = TestClient(env["app"])
    res = anon.get(f"/api/clips/{clip.id}/scenes")
    assert res.status_code == 401


def test_non_owner_receives_safe_404(env, tmp_path, monkeypatch):
    """A clip belonging to User A must return 404 for User B, never 403 or data."""
    monkeypatch.setenv("SCENE_LEVEL_EDITING_ENABLED", "true")
    owner_client = _signup(env, "owner_a@example.com")
    owner_id = owner_client.get("/api/auth/me").json()["user"]["id"]
    clip, _ = _create_clip_with_retained_inputs(env, owner_id, tmp_path)

    other_client = _signup(env, "other_b@example.com")
    res = other_client.get(f"/api/clips/{clip.id}/scenes")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "not_found"

    # Also for preview
    preview_res = other_client.get(f"/api/clips/{clip.id}/scenes/2/1/preview")
    assert preview_res.status_code == 404
    assert preview_res.json()["error"]["code"] == "not_found"


def test_invalid_clip_id_safely_rejected(env, monkeypatch):
    """Non-existent clip ID returns 404."""
    monkeypatch.setenv("SCENE_LEVEL_EDITING_ENABLED", "true")
    client = _signup(env, "valid_user@example.com")
    fake_id = "00000000-0000-0000-0000-000000000000"
    res = client.get(f"/api/clips/{fake_id}/scenes")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "not_found"


# --------------------------------------------------------------------------- #
# Manifest Schema & Content Tests
# --------------------------------------------------------------------------- #

def test_authenticated_owner_can_retrieve_manifest(env, tmp_path, monkeypatch):
    """Owner successfully retrieves safe, complete scene manifest."""
    monkeypatch.setenv("SCENE_LEVEL_EDITING_ENABLED", "true")
    client = _signup(env, "happy_owner@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip, _ = _create_clip_with_retained_inputs(env, user_id, tmp_path)

    res = client.get(f"/api/clips/{clip.id}/scenes")
    assert res.status_code == 200
    data = res.json()

    assert data["clipId"] == clip.id
    assert data["jobId"] == clip.job_id
    assert data["title"] == "Why Bridges Sway"
    assert data["state"] == "needs_review"
    assert data["unresolvedCount"] == 1
    assert data["canReRender"] is True
    assert data["totalDuration"] > 0

    shots = data["shots"]
    assert len(shots) == 3

    # Deterministic sceneId
    assert [s["sceneId"] for s in shots] == ["1:1", "2:1", "2:2"]

    # Narration extracted correctly from beat
    assert shots[0]["narration"] == "Look up at the sky right now."
    assert shots[1]["narration"] == "The eclipse is starting."
    assert shots[2]["narration"] == "The eclipse is starting."

    # Visual Intent
    assert shots[0]["visualIntent"] == "clouds passing sun"
    assert shots[1]["visualIntent"] == "dark eclipse sky"

    # Provenance
    assert shots[0]["provenance"] == "UNVERIFIED"
    assert shots[1]["provenance"] == "VERIFIED_STOCK"
    assert shots[2]["provenance"] == "VERIFIED_PROCEDURAL"

    # Status
    assert shots[0]["status"] == "needs_review"
    assert shots[1]["status"] == "verified"
    assert shots[2]["status"] == "card_fallback"

    # MustShow contract
    assert shots[0]["mustShow"]["subject"] == "solar eclipse sky"
    assert shots[1]["mustShow"]["subject"] == "solar eclipse sky"
    assert "solar panels" in shots[0]["mustShow"]["forbidden"]
    assert "solar panels" in shots[1]["mustShow"]["forbidden"]
    assert shots[2]["mustShow"]["subject"] == ""

    # Preview availability
    assert shots[0]["previewAvailable"] is False  # deleted temp dir
    assert shots[0]["previewUrl"] is None
    assert shots[1]["previewAvailable"] is True   # cached in STOCK_CACHE
    assert shots[1]["previewUrl"] == f"/api/clips/{clip.id}/scenes/2/1/preview"
    assert shots[2]["previewAvailable"] is False
    assert shots[2]["previewUrl"] is None


def test_internal_diagnostics_and_paths_are_scrubbed(env, tmp_path, monkeypatch):
    """Never expose internal model names, exception details, prompts, or filesystem paths."""
    monkeypatch.setenv("SCENE_LEVEL_EDITING_ENABLED", "true")
    client = _signup(env, "privacy@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip, cached_path = _create_clip_with_retained_inputs(env, user_id, tmp_path)

    res = client.get(f"/api/clips/{clip.id}/scenes")
    assert res.status_code == 200
    blob = json.dumps(res.json()).lower()

    # Diagnostics that must NEVER appear
    forbidden_tokens = [
        "gemini",
        "flash-lite",
        "budget_exhausted",
        "skateboarder",
        "promptversion",
        "cached_shot_file",
        "/tmp/",
        "/root/",
        cached_path.lower(),
    ]
    for token in forbidden_tokens:
        assert token not in blob, f"Information leak detected: {token}"


# --------------------------------------------------------------------------- #
# Preview Endpoint Tests
# --------------------------------------------------------------------------- #

def test_preview_endpoint_serves_cached_media_to_owner(env, tmp_path, monkeypatch):
    """Owner can stream cached shot media from STOCK_CACHE."""
    monkeypatch.setenv("SCENE_LEVEL_EDITING_ENABLED", "true")
    client = _signup(env, "preview_owner@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip, cached_path = _create_clip_with_retained_inputs(env, user_id, tmp_path)

    res = client.get(f"/api/clips/{clip.id}/scenes/2/1/preview")
    assert res.status_code == 200
    assert res.headers["content-type"] == "video/mp4"
    assert res.headers["cache-control"] == "private, no-store"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.content == MP4


def test_preview_endpoint_rejects_missing_or_evicted_media(env, tmp_path, monkeypatch):
    """Shot whose footage was deleted or never in cache returns safe 404."""
    monkeypatch.setenv("SCENE_LEVEL_EDITING_ENABLED", "true")
    client = _signup(env, "evicted@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip, _ = _create_clip_with_retained_inputs(env, user_id, tmp_path)

    # Shot 1:1 points to deleted temp dir
    res = client.get(f"/api/clips/{clip.id}/scenes/1/1/preview")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "preview_not_found"


def test_preview_endpoint_prevents_arbitrary_file_read(env, tmp_path, monkeypatch):
    """Path traversal outside of STOCK_CACHE is strictly blocked with 404."""
    monkeypatch.setenv("SCENE_LEVEL_EDITING_ENABLED", "true")
    client = _signup(env, "traversal@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip, _ = _create_clip_with_retained_inputs(env, user_id, tmp_path)

    # Overwrite inputs.json to point shot to an outside file
    outside_file = tmp_path / "secret.txt"
    outside_file.write_text("SUPER_SECRET_KEY")
    place = render_inputs.directory(clip.job_id)
    with open(os.path.join(place, "inputs.json"), "w", encoding="utf-8") as handle:
        json.dump({
            "jobId": clip.job_id,
            "script": {"beats": []},
            "durations": [3.0],
            "shots": [
                {"path": str(outside_file), "seconds": 3.0, "start": 0.0,
                 "provenance": {"beat": 1, "shot": 1}}
            ]
        }, handle)

    res = client.get(f"/api/clips/{clip.id}/scenes/1/1/preview")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "preview_forbidden"
    assert "SUPER_SECRET_KEY" not in res.text


# --------------------------------------------------------------------------- #
# Graceful Fallback Without Retained Inputs
# --------------------------------------------------------------------------- #

def test_manifest_graceful_when_retained_inputs_pruned(env, monkeypatch):
    """When render_inputs directory is missing/pruned, manifest still succeeds."""
    monkeypatch.setenv("SCENE_LEVEL_EDITING_ENABLED", "true")
    client = _signup(env, "pruned@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]

    # Create clip without writing inputs.json
    with env["Maker"]() as session:
        job = Job(user_id=user_id, kind=JobKind.faceless,
                  status=JobStatus.succeeded, params={})
        session.add(job)
        session.flush()
        key = secrets.token_urlsafe(24)
        storage.backend().write_stream(key, iter([MP4]), "video/mp4")
        clip = Asset(user_id=user_id, job_id=job.id, kind=AssetKind.clip,
                     storage_key=key, display_name="pruned.mp4",
                     content_type="video/mp4", size_bytes=len(MP4),
                     duration_seconds=9.0,
                     meta=MANIFEST_META)
        session.add(clip)
        session.commit()
        session.expunge(clip)

    res = client.get(f"/api/clips/{clip.id}/scenes")
    assert res.status_code == 200
    data = res.json()
    assert data["canReRender"] is False
    assert len(data["shots"]) == 3
    for s in data["shots"]:
        assert s["previewAvailable"] is False
        assert s["previewUrl"] is None

def test_provenance_mapping_variants_and_decisions(env, monkeypatch):
    """Verify all 4 bounded provenance states + UNVERIFIED, plus operator decisions."""
    monkeypatch.setenv("SCENE_LEVEL_EDITING_ENABLED", "true")
    client = _signup(env, "prov_test@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]

    meta = {
        "title": "Multi-Provenance Video",
        "needsSceneReview": False,
        "sceneDecisions": {
            "2:1": {"decision": "accepted", "at": "2026-09-13T12:00:00Z", "by": "admin-1", "note": "fine"}
        },
        "attribution": [
            {
                "beat": 1, "shot": 1, "query": "mars rover",
                "provider": "nasa", "asset_id": "PIA12345",
                "verificationState": "verified", "verificationStatus": "verified",
            },
            {
                "beat": 2, "shot": 1, "query": "alien landscape",
                "provider": "cloudflare", "asset_id": "cf-ai-1",
                "verificationState": "verified", "verificationStatus": "verified",
            },
            {
                "beat": 3, "shot": 1, "query": "ocean waves",
                "provider": "pexels", "asset_id": "px-999",
                "verificationState": "verified", "verificationStatus": "verified",
            },
            {
                "beat": 4, "shot": 1, "query": "abstract gradient",
                "provider": "rshorts-generated", "asset_id": "gradient-4-1",
            },
            {
                "beat": 5, "shot": 1, "query": "cloudy sunset",
                "provider": "pexels", "asset_id": "px-111",
                "verificationState": "uninspected", "verificationStatus": "unverified",
                "needsReview": True,
            }
        ]
    }

    with env["Maker"]() as session:
        job = Job(user_id=user_id, kind=JobKind.faceless, status=JobStatus.succeeded, params={})
        session.add(job)
        session.flush()
        key = secrets.token_urlsafe(24)
        storage.backend().write_stream(key, iter([MP4]), "video/mp4")
        clip = Asset(user_id=user_id, job_id=job.id, kind=AssetKind.clip,
                     storage_key=key, display_name="prov.mp4",
                     content_type="video/mp4", size_bytes=len(MP4),
                     duration_seconds=25.0,
                     meta=meta)
        session.add(clip)
        session.commit()
        session.expunge(clip)

    res = client.get(f"/api/clips/{clip.id}/scenes")
    assert res.status_code == 200
    shots = res.json()["shots"]
    assert len(shots) == 5

    # 1. REAL_SOURCE (NASA)
    assert shots[0]["sceneId"] == "1:1"
    assert shots[0]["provenance"] == "VERIFIED_REAL_SOURCE"
    assert shots[0]["status"] == "verified"
    assert shots[0]["decision"] is None

    # 2. AI (Cloudflare) + Operator Decision
    assert shots[1]["sceneId"] == "2:1"
    assert shots[1]["provenance"] == "VERIFIED_AI"
    assert shots[1]["status"] == "accepted_override"
    assert shots[1]["decision"] == {"decision": "accepted", "at": "2026-09-13T12:00:00Z"}
    # Verify internal admin id "admin-1" and note were scrubbed from decision
    assert "admin-1" not in json.dumps(shots[1]["decision"])

    # 3. STOCK (Pexels verified)
    assert shots[2]["sceneId"] == "3:1"
    assert shots[2]["provenance"] == "VERIFIED_STOCK"
    assert shots[2]["status"] == "verified"

    # 4. PROCEDURAL (Gradient card)
    assert shots[3]["sceneId"] == "4:1"
    assert shots[3]["provenance"] == "VERIFIED_PROCEDURAL"
    assert shots[3]["status"] == "card_fallback"

    # 5. UNVERIFIED
    assert shots[4]["sceneId"] == "5:1"
    assert shots[4]["provenance"] == "UNVERIFIED"
    assert shots[4]["status"] == "needs_review"

