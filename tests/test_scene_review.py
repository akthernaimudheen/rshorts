"""Resolving a held export, and the ways that could be faked.

FIRST-PARTY TEST.

The gate is only defensible if there is a way out of it. That way must not
become a way around it: a replacement that skipped verification, or one judged
against a requirement the operator supplied, would launder unchecked footage
past the check that exists to catch it.
"""

import json
import os
import secrets

import pytest
from starlette.testclient import TestClient

import export_gate
import render_inputs
import scene_review
import scene_vision
import stock_media
import storage
from test_api_beta_integration import (  # noqa: F401
    GOOD_PASSWORD, MP4, _admin, _signup, env)

MUST_SHOW = {"subject": "a suspension bridge deck", "action": "flexing in wind",
             "setting": "a real bridge outdoors",
             "relationship": "", "forbidden": ["skateboarder"]}

FLAGGED = {
    "title": "Why Bridges Sway",
    "needsSceneReview": True,
    "unresolvedScenes": [{"beat": 1, "shot": 1, "query": "bridge deck vibrating",
                          "status": "unverified_budget_exhausted"}],
    "attribution": [
        {"beat": 1, "shot": 1, "query": "bridge deck vibrating",
         "provider": "pexels", "asset_id": "36861575",
         "verificationState": "uninspected",
         "verificationStatus": "unverified_budget_exhausted",
         "verificationReason": "budget_exhausted",
         "reviewReason": "uninspected: inspection budget spent",
         "forcedFallback": True, "rejectedBefore": 4,
         "needsReview": True, "mustShow": MUST_SHOW,
         "verification": {"detail": "a skateboarder doing tricks on a bridge"}},
        {"beat": 2, "shot": 1, "query": "long bridge arch",
         "provider": "pexels", "asset_id": "39151353",
         "verificationState": "verified", "verificationStatus": "verified",
         "needsReview": False, "mustShow": MUST_SHOW,
         "verification": {"detail": "stone bridge arches", "confidence": 0.9}},
    ],
}


@pytest.fixture(autouse=True)
def gate_on(monkeypatch):
    monkeypatch.setenv("BETA_HOLD_FLAGGED_EXPORTS", "true")


# --------------------------------------------------------------------------- #
# outstanding scenes
# --------------------------------------------------------------------------- #

def test_a_flagged_scene_starts_outstanding():
    assert len(scene_review.outstanding(FLAGGED)) == 1
    assert scene_review.all_resolved(FLAGGED) is False


def test_accepting_resolves_it():
    class _Admin:
        id = "admin-1"
    after = scene_review.accept(FLAGGED, beat=1, shot=1, actor=_Admin(),
                                note="fine")
    assert scene_review.all_resolved(after)
    assert scene_review.outstanding(after) == []


def test_an_acceptance_is_recorded_as_an_override_not_a_pass():
    """The verifier rejected a clip whose own reason described a match, and it
    will again. Overruling it is legitimate; recording it as a pass is not."""
    class _Admin:
        id = "admin-1"
    after = scene_review.accept(FLAGGED, beat=1, shot=1, actor=_Admin())
    entry = [row for row in after["attribution"]
             if row["beat"] == 1 and row["shot"] == 1][0]
    assert entry["verificationState"] == "uninspected"
    assert entry["needsReview"] is True
    decision = scene_review.decisions(after)["1:1"]
    assert decision["decision"] == "accepted" and decision["by"] == "admin-1"


def test_a_clean_export_has_nothing_outstanding():
    assert scene_review.all_resolved({"needsSceneReview": False}) is True
    assert scene_review.all_resolved({}) is True


def test_the_shot_list_shows_every_shot_not_only_the_broken_ones():
    """An operator judging one scene needs to see what sits either side."""
    rows = scene_review.shots(FLAGGED)
    assert len(rows) == 2
    assert {row["status"] for row in rows} == {
        "unverified_budget_exhausted", "verified"}


def test_the_operator_view_carries_the_diagnostics():
    row = [r for r in scene_review.shots(FLAGGED) if r["beat"] == 1][0]
    assert row["saw"] == "a skateboarder doing tricks on a bridge"
    assert row["forcedFallback"] is True and row["rejectedBefore"] == 4


# --------------------------------------------------------------------------- #
# replacement goes through the real pipeline
# --------------------------------------------------------------------------- #

def test_the_requirement_comes_from_the_render_not_the_request():
    """Otherwise a replacement could move the target until something passed."""
    entry = FLAGGED["attribution"][0]
    need = scene_review._requirement_from(entry)
    assert need.subject == "a suspension bridge deck"
    assert need.forbidden == ("skateboarder",)


def test_a_replacement_is_verified_by_the_same_checker(monkeypatch, tmp_path,
                                                       env):
    """A replacement path with its own, looser search would be a way to
    launder unchecked footage past the gate."""
    _admin(env)
    client = _signup(env, "rep@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip = _clip_with_inputs(env, user_id, tmp_path)

    seen = {}

    def fake_fetch(queries, seconds, cache, log=print, exclude=None,
                   inspect=None, inspect_budget=0, **kwargs):
        seen["queries"] = list(queries)
        seen["inspect"] = inspect is not None
        seen["budget"] = inspect_budget
        seen["exclude"] = set(exclude or ())
        return ("/tmp/new.mp4",
                {"query": queries[0], "provider": "pexels", "asset_id": "999",
                 "needsReview": False, "verificationState": scene_vision.VERIFIED,
                 "verificationStatus": "verified",
                 "verification": {"detail": "a bridge deck flexing",
                                  "confidence": 0.9}},
                "network")

    monkeypatch.setattr(stock_media, "fetch", fake_fetch)
    monkeypatch.setenv("SCENE_VISION_ENABLED", "true")

    class _Admin:
        id = "admin-1"
    result = scene_review.replace_scene(clip, beat=1, shot=1,
                                        query="bridge deck sway", actor=_Admin())
    assert result["verified"] is True
    assert seen["inspect"] is True, "verification must run on a replacement"
    assert seen["budget"] == scene_vision.max_candidates()
    assert seen["queries"] == ["bridge deck sway"]


def test_a_replacement_cannot_reuse_a_clip_already_in_the_video(monkeypatch,
                                                                tmp_path, env):
    _admin(env)
    client = _signup(env, "rep2@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip = _clip_with_inputs(env, user_id, tmp_path)
    seen = {}

    def fake_fetch(queries, seconds, cache, log=print, exclude=None, **kwargs):
        seen["exclude"] = set(exclude or ())
        return None

    monkeypatch.setattr(stock_media, "fetch", fake_fetch)

    class _Admin:
        id = "a"
    scene_review.replace_scene(clip, beat=1, shot=1, query="x y", actor=_Admin())
    assert "pexels:39151353" in seen["exclude"]
    assert "pexels:36861575" in seen["exclude"]


def test_an_unverified_replacement_is_offered_but_never_called_a_fix(
        monkeypatch, tmp_path, env):
    _admin(env)
    client = _signup(env, "rep3@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip = _clip_with_inputs(env, user_id, tmp_path)

    monkeypatch.setattr(stock_media, "fetch", lambda *a, **k: (
        "/tmp/x.mp4",
        {"query": "x", "provider": "pexels", "asset_id": "5",
         "needsReview": True,
         "verificationStatus": "unverified_budget_exhausted",
         "verification": {"detail": "still not a bridge"}},
        "network"))

    class _Admin:
        id = "a"
    result = scene_review.replace_scene(clip, beat=1, shot=1, query="x y",
                                        actor=_Admin())
    assert result["found"] is True and result["verified"] is False
    assert clip.meta["sceneDecisions"]["1:1"]["replacement"]["needsReview"] is True
    assert scene_review.outstanding(clip.meta)[0]["beat"] == 1
    assert scene_review._safe_status(
        clip.meta["attribution"][0], scene_review.decisions(clip.meta)["1:1"]
    ) == "needs_review"


def test_verified_replacement_resolves_the_flagged_scene(monkeypatch, tmp_path, env):
    _admin(env)
    client = _signup(env, "rep_verified@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip = _clip_with_inputs(env, user_id, tmp_path)

    monkeypatch.setattr(stock_media, "fetch", lambda *a, **k: (
        "/tmp/verified.mp4",
        {"query": "bridge deck sway", "provider": "pexels", "asset_id": "6",
         "needsReview": False, "verificationState": scene_vision.VERIFIED,
         "verificationStatus": "verified",
         "verification": {"detail": "a bridge deck flexing", "confidence": 0.9}},
        "network"))

    class _Admin:
        id = "a"
    result = scene_review.replace_scene(clip, beat=1, shot=1,
                                        query="bridge deck sway", actor=_Admin())
    assert result["verified"] is True
    assert scene_review.outstanding(clip.meta) == []
    assert scene_review._safe_status(
        clip.meta["attribution"][0], scene_review.decisions(clip.meta)["1:1"]
    ) == "replaced"


def test_replacement_is_refused_when_the_inputs_were_not_retained(env,
                                                                  monkeypatch):
    """An old job, or one where retention failed. Reported, not attempted:
    swapping a record without rebuilding leaves the same wrong clip on screen
    with a note attached."""
    _admin(env)
    client = _signup(env, "rep4@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip = _clip_only(env, user_id)

    class _Admin:
        id = "a"
    with pytest.raises(scene_review.ReplacementUnavailable) as caught:
        scene_review.replace_scene(clip, beat=1, shot=1, query="x y",
                                   actor=_Admin())
    assert caught.value.code == "inputs_missing"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _clip_only(env, user_id, meta=None):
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
                     duration_seconds=12.0,
                     meta=json.loads(json.dumps(meta or FLAGGED)))
        session.add(clip)
        session.commit()
        session.expunge(clip)
        return clip


def _clip_with_inputs(env, user_id, tmp_path, meta=None):
    clip = _clip_only(env, user_id, meta)
    os.environ["RENDER_INPUTS_DIR"] = str(tmp_path / "inputs")
    place = render_inputs.directory(clip.job_id)
    os.makedirs(place, exist_ok=True)
    with open(os.path.join(place, "vo.wav"), "wb") as handle:
        handle.write(b"RIFF" + b"\x00" * 200)
    with open(os.path.join(place, "inputs.json"), "w", encoding="utf-8") as handle:
        json.dump({"jobId": clip.job_id,
                   "script": {"title": "t", "hook": "h",
                              "story_context": "bridges",
                              "beats": [{"narration": "n",
                                         "visual_query": "bridge deck"}]},
                   "durations": [4.0],
                   "shots": [{"path": "/tmp/old.mp4", "seconds": 4.0,
                              "start": 0.0,
                              "provenance": {"beat": 1, "shot": 1}}]}, handle)
    return clip


# --------------------------------------------------------------------------- #
# retained inputs
# --------------------------------------------------------------------------- #

def test_retained_inputs_hold_narration_and_script_not_footage(tmp_path,
                                                               monkeypatch):
    """Real footage already lives in the content-addressed stock cache, so a
    rebuild re-reads it for free. Narration is the paid part and the reason
    this exists: re-synthesising would charge again for the same words."""
    monkeypatch.setenv("RENDER_INPUTS_DIR", str(tmp_path / "store"))
    workdir = tmp_path / "work"
    workdir.mkdir()
    (workdir / "vo.wav").write_bytes(b"RIFF" + b"\x00" * 500)

    class _Script:
        def model_dump(self):
            return {"title": "t", "beats": []}

    saved = render_inputs.save(
        "job-1", workdir=str(workdir), script=_Script(), durations=[3.0],
        shots=[{"path": "/cache/a.mp4", "seconds": 3.0, "start": 0.0,
                "provenance": {"beat": 1, "shot": 1}}])
    assert saved and render_inputs.available("job-1")
    loaded = render_inputs.load("job-1")
    assert loaded["durations"] == [3.0]
    assert loaded["shots"][0]["path"] == "/cache/a.mp4"
    assert os.path.isfile(loaded["voWav"])


def test_nothing_is_retained_without_narration(tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER_INPUTS_DIR", str(tmp_path / "store"))
    workdir = tmp_path / "work"
    workdir.mkdir()

    class _Script:
        def model_dump(self):
            return {}
    assert render_inputs.save("job-2", workdir=str(workdir), script=_Script(),
                              durations=[], shots=[]) is None
    assert render_inputs.available("job-2") is False


def test_a_job_id_cannot_escape_the_inputs_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER_INPUTS_DIR", str(tmp_path / "store"))
    place = render_inputs.directory("../../etc")
    assert os.path.realpath(place).startswith(
        os.path.realpath(str(tmp_path / "store")))


def test_missing_source_rerender_replaces_stale_provenance_with_review_card(
        env, tmp_path, monkeypatch):
    _admin(env)
    client = _signup(env, "rerender_missing@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    meta = json.loads(json.dumps(FLAGGED))
    meta["attribution"][0].update({
        "provider": "pexels", "asset_id": "old-verified",
        "verificationState": "verified", "verificationStatus": "verified",
        "needsReview": False, "query": "bridge deck vibrating",
    })
    meta["unresolvedScenes"] = []
    meta["needsSceneReview"] = False
    clip = _clip_with_inputs(env, user_id, tmp_path, meta=meta)
    clip.meta["sceneDecisions"] = {
        "1:1": {"decision": scene_review.REPLACED, "verified": True,
                "path": "/gone/replacement.mp4", "applied": False}
    }
    clip.meta["attribution"][0]["provider"] = "pexels"
    clip.meta["attribution"][0]["asset_id"] = "old-verified"
    saved = render_inputs.load(clip.job_id)
    saved["shots"][0]["provenance"] = {
        "beat": 1, "shot": 1, "query": "bridge deck vibrating",
        "provider": "pexels", "asset_id": "old-verified",
        "verificationState": "verified", "verificationStatus": "verified",
        "needsReview": False,
    }
    monkeypatch.setattr(render_inputs, "load", lambda _job_id: saved)

    import faceless_local
    monkeypatch.setattr(faceless_local, "assemble",
                        lambda *args, **kwargs: str(tmp_path / "final.mp4"))
    monkeypatch.setattr(
        faceless_local, "_gradient_card",
        lambda query, dest, seconds, index: open(dest, "wb").write(b"card"))
    (tmp_path / "final.mp4").write_bytes(b"rendered")
    monkeypatch.setattr(storage.backend(), "import_file",
                        lambda key, source, content_type: type("Stored", (), {
                            "size_bytes": os.path.getsize(source)})())

    class _Admin:
        id = "a"
    class _DB:
        def flush(self):
            return None
    result = scene_review.rerender(_DB(), clip, actor=_Admin())
    entry = clip.meta["attribution"][0]
    assert result["missingSources"] == ["1:1"]
    assert entry["provider"] == "rshorts-generated"
    assert entry["asset_id"] != "old-verified"
    assert entry["verified"] is False
    assert entry["needsReview"] is True
    assert entry["verificationStatus"] == "fallback_unverified"
    assert clip.meta["needsSceneReview"] is True
    assert clip.meta["unresolvedScenes"][0]["status"] == "fallback_unverified"
    assert export_gate.state(clip.meta) == export_gate.NEEDS_REVIEW


def test_deciding_an_export_discards_its_retained_inputs(env, tmp_path,
                                                         monkeypatch):
    """Once decided there is nothing left to re-render, and the narration is
    customer audio we have no further reason to keep."""
    monkeypatch.setenv("RENDER_INPUTS_DIR", str(tmp_path / "store"))
    _admin(env)
    client = _signup(env, "disc@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip = _clip_with_inputs(env, user_id, tmp_path)
    assert render_inputs.available(clip.job_id)

    operator = TestClient(env["app"])
    reply = operator.post("/api/auth/login",
                          json={"email": "admin@example.com",
                                "password": GOOD_PASSWORD})
    operator.headers.update({"X-CSRF-Token": reply.json()["csrfToken"]})
    assert operator.post(f"/api/admin/clips/{clip.id}/reject",
                         json={"note": "no"}).status_code == 200
    assert render_inputs.available(clip.job_id) is False


# --------------------------------------------------------------------------- #
# release requires a decision on every flagged scene
# --------------------------------------------------------------------------- #

def test_release_is_refused_while_a_scene_is_outstanding(env, tmp_path):
    _admin(env)
    client = _signup(env, "out@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip = _clip_only(env, user_id)

    operator = TestClient(env["app"])
    reply = operator.post("/api/auth/login",
                          json={"email": "admin@example.com",
                                "password": GOOD_PASSWORD})
    operator.headers.update({"X-CSRF-Token": reply.json()["csrfToken"]})
    blocked = operator.post(f"/api/admin/clips/{clip.id}/release", json={})
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "scenes_outstanding"


def test_a_forced_release_is_allowed_and_audited(env):
    """An operator who has decided is allowed to decide. It is recorded as a
    force, so 'released without looking' stays answerable."""
    from sqlalchemy import select

    from db import AuditEvent

    _admin(env)
    client = _signup(env, "force@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip = _clip_only(env, user_id)

    operator = TestClient(env["app"])
    reply = operator.post("/api/auth/login",
                          json={"email": "admin@example.com",
                                "password": GOOD_PASSWORD})
    operator.headers.update({"X-CSRF-Token": reply.json()["csrfToken"]})
    assert operator.post(f"/api/admin/clips/{clip.id}/release",
                         json={"force": True}).status_code == 200
    with env["Maker"]() as session:
        rows = session.execute(select(AuditEvent).where(
            AuditEvent.action == "clip.scene_review_released")).scalars().all()
    assert rows and rows[-1].detail.get("forced") is True


def test_the_owner_never_sees_the_diagnostics(env):
    """No model name, no what-it-saw, no budget. Facts about how we work, not
    about their video, and not actionable by them."""
    _admin(env)
    client = _signup(env, "priv@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    _clip_only(env, user_id)
    row = client.get("/api/clips").json()["clips"][0]
    blob = json.dumps(row).lower()
    for leak in ("gemini", "skateboarder", "budget_exhausted", "confidence",
                 "rejectedbefore", "forcedfallback"):
        assert leak not in blob, leak
    assert row["state"] == export_gate.NEEDS_REVIEW
    assert row["unresolvedSceneCount"] == 1


def test_the_operator_does_see_them(env):
    _admin(env)
    client = _signup(env, "priv2@example.com")
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    clip = _clip_only(env, user_id)

    operator = TestClient(env["app"])
    reply = operator.post("/api/auth/login",
                          json={"email": "admin@example.com",
                                "password": GOOD_PASSWORD})
    operator.headers.update({"X-CSRF-Token": reply.json()["csrfToken"]})
    detail = operator.get(f"/api/admin/clips/{clip.id}/review").json()
    blob = json.dumps(detail).lower()
    assert "skateboarder" in blob and "budget_exhausted" in blob
    assert detail["clip"]["reservation"] in ("held", "none")
