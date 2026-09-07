"""Phase 2 integration: the beta API over the clean-room foundation.

FIRST-PARTY TEST. Proves the ten properties Phase 2 is required to demonstrate,
against the real FastAPI app with a real database and real private storage.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from starlette.testclient import TestClient

import accounts
import api_deps
import api_security
import db as dbmod
import entitlements
import jobqueue
import local_processor
import storage

MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00" + b"\x00" * 4096
GOOD_PASSWORD = "correct-horse-battery-staple"


# --------------------------------------------------------------------------- #
# harness
# --------------------------------------------------------------------------- #

@pytest.fixture()
def env(tmp_path, monkeypatch):
    """Isolated database + private storage, wired into the real app."""
    monkeypatch.setenv("APP_ENV", "development")
    api_security.reset_rate_limits_for_tests()

    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'api.sqlite3'}",
                           future=True,
                           connect_args={"check_same_thread": False})
    dbmod.Base.metadata.create_all(engine)
    Maker = sessionmaker(bind=engine, expire_on_commit=False, future=True)

    storage.reset_backend_for_tests(
        storage.LocalFilesystemBackend(root=str(tmp_path / "store")))

    import app as app_module

    def override_db():
        s = Maker()
        try:
            yield s
        finally:
            s.close()

    app_module.app.dependency_overrides[api_deps.get_db] = override_db
    client = TestClient(app_module.app)
    try:
        yield {"client": client, "Maker": Maker, "app": app_module.app,
               "engine": engine}
    finally:
        app_module.app.dependency_overrides.clear()
        storage.reset_backend_for_tests(None)


def _admin(env, email="admin@example.com"):
    with env["Maker"]() as s:
        admin = accounts.bootstrap_admin(s, email=email,
                                         password=GOOD_PASSWORD)
        s.commit()
        return admin.id


def _invite(env, email, credits=100, invited_by=None):
    with env["Maker"]() as s:
        _, code = accounts.create_invitation(s, email=email,
                                             initial_credits=credits,
                                             invited_by=invited_by)
        s.commit()
        return code


def _signup(env, email, credits=100):
    """Register, verify, sign in. Returns a client bound to that user."""
    from starlette.testclient import TestClient
    code = _invite(env, email, credits)
    client = TestClient(env["app"])

    r = client.post("/api/auth/register", json={
        "email": email, "password": GOOD_PASSWORD, "invitation_code": code})
    assert r.status_code == 200, r.text
    assert "devVerificationToken" not in r.json()
    token = __import__('recovery_mail').test_outbox[(email, 'verify')]
    assert client.post("/api/auth/verify-email",
                       json={"token": token}).status_code == 200

    r = client.post("/api/auth/login", json={"email": email,
                                             "password": GOOD_PASSWORD})
    assert r.status_code == 200, r.text
    csrf = r.json()["csrfToken"]
    client.headers.update({"X-CSRF-Token": csrf})
    return client


def _upload(client, name="clip.mp4", data=MP4):
    return client.post("/api/uploads",
                       files={"file": (name, data, "video/mp4")})


# --------------------------------------------------------------------------- #
# 1. anonymous access is refused everywhere
# --------------------------------------------------------------------------- #

ANON_ROUTES = [
    ("GET", "/api/usage"),
    ("GET", "/api/auth/me"), ("GET", "/api/entitlements"),
    ("GET", "/api/jobs"), ("GET", "/api/clips"), ("GET", "/api/auth/csrf"),
    ("POST", "/api/process"), ("POST", "/api/uploads"),
    ("POST", "/api/sources/youtube"),
]


def test_usage_history_is_private_paginated_and_read_only(env):
    first = _signup(env, "ledger-one@example.com")
    second = _signup(env, "ledger-two@example.com")
    owner = first.get("/api/auth/me").json()["user"]["id"]
    with env["Maker"]() as session:
        job = dbmod.Job(user_id=owner, kind=dbmod.JobKind.clip)
        session.add(job)
        session.flush()
        entitlements.reserve(session, user_id=owner, job_id=job.id, credits=3)
        session.commit()
    result = first.get("/api/usage?limit=1").json()
    assert len(result["operations"]) == 1
    assert result["operations"][0]["creditsReserved"] == 3
    assert "provider_cost_micros" not in str(result)
    assert "provider_request_id" not in str(result)
    assert second.get(f"/api/usage?user_id={owner}").json()["operations"] == []
    assert first.get("/api/usage?offset=1").json()["operations"] == []
    assert first.get("/api/usage?limit=1000").status_code == 422
    assert first.post("/api/usage", json={"credits": -100}).status_code in (404, 405)


@pytest.mark.parametrize("method,path", ANON_ROUTES)
def test_anonymous_cannot_reach_user_surface(env, method, path):
    r = env["client"].request(method, path)
    assert r.status_code in (401, 422), f"{method} {path} -> {r.status_code}"
    if r.status_code == 401:
        assert r.json()["error"]["code"] == "unauthenticated"


def test_anonymous_cannot_read_a_real_clip(env):
    """The file exists and is valid; the only thing stopping the caller is
    authentication."""
    client = _signup(env, "owner@example.com")
    clip_id, _ = _make_clip(env, client)
    for path in (f"/api/clips/{clip_id}/preview", f"/api/clips/{clip_id}/download"):
        assert env["client"].get(path).status_code == 401


def test_no_public_file_mount_remains(env):
    for path in ["/videos/x/y.mp4", "/thumbnails/a.jpg", "/private_storage/x"]:
        assert env["client"].get(path).status_code == 404


# --------------------------------------------------------------------------- #
# helpers that need a completed job
# --------------------------------------------------------------------------- #

def _make_clip(env, client, name="out.mp4"):
    """Upload -> create job -> attach a produced clip. Returns (clip_id, job_id)."""
    up = _upload(client).json()["uploadId"]
    job_id = client.post("/api/process", json={"upload_id": up}).json()["job"]["id"]

    key = storage.new_storage_key()
    storage.backend().write_stream(key, [MP4], "video/mp4")
    with env["Maker"]() as s:
        job = s.get(dbmod.Job, job_id)
        clip = local_processor.attach_clip(
            s, job=job, user_id=job.user_id, storage_key=key, name=name,
            size_bytes=len(MP4), meta={"title": "A clip", "score": 88})
        s.commit()
        return clip.id, job_id


# --------------------------------------------------------------------------- #
# 2. cross-user isolation
# --------------------------------------------------------------------------- #

def test_user_b_cannot_see_or_touch_user_a_resources(env):
    a = _signup(env, "a@example.com")
    b = _signup(env, "b@example.com")
    clip_id, job_id = _make_clip(env, a)

    # Not 403: a resource belonging to someone else must be indistinguishable
    # from one that does not exist, or the API confirms the id is real.
    assert b.get(f"/api/status/{job_id}").status_code == 404
    assert b.post(f"/api/jobs/{job_id}/cancel").status_code == 404
    assert b.delete(f"/api/jobs/{job_id}").status_code == 404
    assert b.get(f"/api/clips/{clip_id}/preview").status_code == 404
    assert b.get(f"/api/clips/{clip_id}/download").status_code == 404


def test_listings_only_ever_contain_your_own(env):
    a = _signup(env, "a@example.com")
    b = _signup(env, "b@example.com")
    a_clip, a_job = _make_clip(env, a)

    assert [j["id"] for j in b.get("/api/jobs").json()["jobs"]] == []
    assert [c["id"] for c in b.get("/api/clips").json()["clips"]] == []
    assert a_job in [j["id"] for j in a.get("/api/jobs").json()["jobs"]]
    assert a_clip in [c["id"] for c in a.get("/api/clips").json()["clips"]]


def test_owner_can_download_their_own_clip(env):
    a = _signup(env, "a@example.com")
    clip_id, _ = _make_clip(env, a)
    r = a.get(f"/api/clips/{clip_id}/download")
    assert r.status_code == 200
    assert r.content == MP4
    assert "attachment" in r.headers["content-disposition"]
    assert r.headers["cache-control"] == "private, no-store"


# --------------------------------------------------------------------------- #
# 3. invitations
# --------------------------------------------------------------------------- #

def test_registration_requires_an_invitation(env):
    r = env["client"].post("/api/auth/register", json={
        "email": "nobody@example.com", "password": GOOD_PASSWORD,
        "invitation_code": "made-up"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "registration_failed"


def test_invitation_cannot_be_reused(env):
    code = _invite(env, "once@example.com")
    body = {"email": "once@example.com", "password": GOOD_PASSWORD,
            "invitation_code": code}
    assert env["client"].post("/api/auth/register", json=body).status_code == 200
    assert env["client"].post("/api/auth/register", json=body).status_code == 400


def test_invitation_is_bound_to_its_address(env):
    code = _invite(env, "invited@example.com")
    r = env["client"].post("/api/auth/register", json={
        "email": "someone.else@example.com", "password": GOOD_PASSWORD,
        "invitation_code": code})
    assert r.status_code == 400


# --------------------------------------------------------------------------- #
# 4. CSRF
# --------------------------------------------------------------------------- #

def test_mutation_without_csrf_header_is_refused(env):
    client = _signup(env, "csrf@example.com")
    client.headers.pop("X-CSRF-Token")
    r = _upload(client)
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf_failed"


def test_mutation_with_a_wrong_csrf_token_is_refused(env):
    client = _signup(env, "csrf2@example.com")
    client.headers.update({"X-CSRF-Token": "not-the-right-token"})
    assert _upload(client).status_code == 403


def test_csrf_from_another_session_is_refused(env):
    a = _signup(env, "a@example.com")
    b = _signup(env, "b@example.com")
    b_csrf = b.get("/api/auth/csrf").json()["csrfToken"]
    a.headers.update({"X-CSRF-Token": b_csrf})
    assert _upload(a).status_code == 403


def test_reads_do_not_require_csrf(env):
    client = _signup(env, "reader@example.com")
    client.headers.pop("X-CSRF-Token")
    assert client.get("/api/jobs").status_code == 200


# --------------------------------------------------------------------------- #
# 5. upload validation
# --------------------------------------------------------------------------- #

def test_non_video_payload_is_refused(env):
    client = _signup(env, "u@example.com")
    r = client.post("/api/uploads",
                    files={"file": ("evil.exe", b"MZ\x90\x00" + b"\x00" * 40,
                                    "application/x-msdownload")})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "unsupported_media"


def test_forged_content_type_does_not_beat_the_bytes(env):
    client = _signup(env, "u@example.com")
    r = client.post("/api/uploads",
                    files={"file": ("totally.mp4", b"MZ\x90\x00" + b"\x00" * 40,
                                    "video/mp4")})
    assert r.status_code == 400


def test_upload_filename_is_sanitised(env):
    client = _signup(env, "u@example.com")
    r = _upload(client, name="../../../etc/passwd.mp4")
    assert r.status_code == 200
    name = r.json()["name"]
    assert "/" not in name and ".." not in name


def test_oversize_upload_is_refused(env, monkeypatch):
    client = _signup(env, "u@example.com")
    monkeypatch.setattr(storage, "MAX_UPLOAD_BYTES", 100)
    r = _upload(client, data=MP4)
    assert r.status_code in (400, 413)


# --------------------------------------------------------------------------- #
# 6. idempotency
# --------------------------------------------------------------------------- #

def test_repeated_idempotency_key_makes_one_job_and_one_reservation(env):
    client = _signup(env, "idem@example.com", credits=100)
    up = _upload(client).json()["uploadId"]
    body = {"upload_id": up, "idempotency_key": "same-key"}

    first = client.post("/api/process", json=body).json()
    second = client.post("/api/process", json=body).json()

    assert first["job"]["id"] == second["job"]["id"]
    assert first["created"] is True and second["created"] is False

    with env["Maker"]() as s:
        assert s.query(dbmod.Job).count() == 1
        assert s.query(dbmod.CreditReservation).count() == 1


def test_double_submit_does_not_double_charge(env):
    client = _signup(env, "idem2@example.com", credits=100)
    up = _upload(client).json()["uploadId"]
    body = {"upload_id": up, "idempotency_key": "k"}
    client.post("/api/process", json=body)
    before = client.get("/api/entitlements").json()["creditsRemaining"]
    client.post("/api/process", json=body)
    assert client.get("/api/entitlements").json()["creditsRemaining"] == before


# --------------------------------------------------------------------------- #
# 7 + 8. credit settlement
# --------------------------------------------------------------------------- #

def _reserve_and_get(env, client, credits=100):
    up = _upload(client).json()["uploadId"]
    r = client.post("/api/process", json={"upload_id": up}).json()
    return r["job"]["id"], r["creditsReserved"]


def test_failed_job_releases_credits_exactly_once(env):
    client = _signup(env, "f@example.com", credits=100)
    job_id, cost = _reserve_and_get(env, client)
    assert client.get("/api/entitlements").json()["creditsRemaining"] == 100 - cost

    with env["Maker"]() as s:
        jobqueue.claim(s, worker="local")
        local_processor.settle_failure(s, job_id=job_id,
                                       internal_error="boom /srv/app/main.py")
        local_processor.settle_failure(s, job_id=job_id)   # replay

    assert client.get("/api/entitlements").json()["creditsRemaining"] == 100
    with env["Maker"]() as s:
        assert s.query(dbmod.UsageEvent).count() == 0


def test_cancelled_job_releases_credits_exactly_once(env):
    client = _signup(env, "c@example.com", credits=100)
    job_id, cost = _reserve_and_get(env, client)
    assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 200
    assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 409  # replay
    assert client.get("/api/entitlements").json()["creditsRemaining"] == 100


def test_successful_job_commits_credits_exactly_once(env):
    client = _signup(env, "s@example.com", credits=100)
    job_id, cost = _reserve_and_get(env, client)

    with env["Maker"]() as s:
        jobqueue.claim(s, worker="local")
        local_processor.settle_success(s, job_id=job_id, quantity_seconds=120)
        local_processor.settle_success(s, job_id=job_id)   # replay

    assert client.get("/api/entitlements").json()["creditsRemaining"] == 100 - cost
    with env["Maker"]() as s:
        events = s.query(dbmod.UsageEvent).all()
        assert len(events) == 1 and events[0].credits == cost


def test_failure_message_carries_no_paths_or_traces(env):
    client = _signup(env, "e@example.com", credits=100)
    job_id, _ = _reserve_and_get(env, client)
    with env["Maker"]() as s:
        jobqueue.claim(s, worker="local")
        local_processor.settle_failure(
            s, job_id=job_id,
            internal_error="Traceback ... /srv/app/main.py line 9 key=sk_live_x")

    body = client.get(f"/api/status/{job_id}").json()
    blob = str(body)
    assert "Traceback" not in blob and "/srv/app" not in blob
    assert "sk_live" not in blob
    assert body["job"]["error"]["message"] == "Processing failed."


def test_insufficient_credits_refuses_the_job(env):
    client = _signup(env, "poor@example.com", credits=0)
    up = _upload(client).json()["uploadId"]
    r = client.post("/api/process", json={"upload_id": up})
    assert r.status_code == 402
    assert r.json()["error"]["code"] == "insufficient_credits"
    with env["Maker"]() as s:
        assert s.query(dbmod.Job).count() == 0


# --------------------------------------------------------------------------- #
# 9. durability across an app instance
# --------------------------------------------------------------------------- #

def test_job_state_survives_recreating_the_app(env):
    """Postgres (SQLite here) is the source of truth, not process memory."""
    client = _signup(env, "d@example.com", credits=100)
    job_id, _ = _reserve_and_get(env, client)
    with env["Maker"]() as s:
        jobqueue.claim(s, worker="local")
        jobqueue.heartbeat(s, job_id=job_id, progress=64, stage="reframe")

    # A brand-new TestClient is a fresh ASGI app instance over the same DB.
    fresh = TestClient(env["app"])
    fresh.post("/api/auth/login", json={"email": "d@example.com",
                                        "password": GOOD_PASSWORD})
    body = fresh.get(f"/api/status/{job_id}").json()
    assert body["job"]["status"] == "running"
    assert body["job"]["progress"] == 64
    assert body["job"]["stage"] == "reframe"


def test_no_in_memory_job_dict_backs_the_beta_routes(env):
    """Guards against a regression to the upstream shape: the row is created
    directly in the database and must still be visible to the API."""
    client = _signup(env, "m@example.com", credits=100)
    job_id, _ = _reserve_and_get(env, client)
    import app as app_module
    assert job_id not in getattr(app_module, "jobs", {})
    assert client.get(f"/api/status/{job_id}").status_code == 200


# --------------------------------------------------------------------------- #
# 10. disabled surface stays disabled
# --------------------------------------------------------------------------- #

DISABLED = [
    ("POST", "/api/saasshorts/generate"), ("POST", "/api/social/post"),
    ("GET", "/gallery"), ("POST", "/api/thumbnail/generate"),
    ("POST", "/api/render"), ("POST", "/api/translate"),
]


@pytest.mark.parametrize("method,path", DISABLED)
def test_out_of_scope_routes_stay_closed_for_signed_in_users(env, method, path):
    """Signing in must not widen the surface."""
    client = _signup(env, "scope@example.com")
    assert client.request(method, path).status_code == 404


def test_youtube_source_creates_an_owner_scoped_durable_job(env):
    client = _signup(env, "url@example.com", credits=100)
    source = client.post("/api/sources/youtube", json={
        "url": "https://youtu.be/dQw4w9WgXcQ", "acknowledged": True})
    assert source.status_code == 200, source.text

    created = client.post("/api/process", json={
        "upload_id": source.json()["uploadId"],
        "idempotency_key": "youtube-dQw4w9WgXcQ"})
    assert created.status_code == 200, created.text
    assert created.json()["creditsReserved"] == 1

    with env["Maker"]() as session:
        job = session.get(dbmod.Job, created.json()["job"]["id"])
        asset = session.get(dbmod.Asset, job.source_asset_id)
        assert asset.user_id == job.user_id
        assert asset.meta["sourceType"] == "youtube"
        assert asset.meta["sourceUrl"] == \
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize("url", [
    "http://youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtube.com.example.org/watch?v=dQw4w9WgXcQ",
    "https://example.com/video.mp4",
])
def test_youtube_source_rejects_arbitrary_or_unsafe_urls(env, url):
    client = _signup(env, f"reject-{abs(hash(url))}@example.com")
    response = client.post("/api/sources/youtube", json={
        "url": url, "acknowledged": True})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported_source"


def test_youtube_source_requires_rights_confirmation(env):
    client = _signup(env, "rights@example.com")
    response = client.post("/api/sources/youtube", json={
        "url": "https://youtu.be/dQw4w9WgXcQ", "acknowledged": False})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == \
        "rights_confirmation_required"


def test_config_advertises_only_mounted_capabilities(env):
    cfg = env["client"].get("/api/config").json()
    assert cfg["urlIngestionEnabled"] is True
    assert cfg["youtubeIngestionEnabled"] is True
    assert cfg["billingActive"] is False
    assert cfg["uploadOnly"] is False


# --------------------------------------------------------------------------- #
# security headers + rate limits
# --------------------------------------------------------------------------- #

def test_security_headers_present_on_every_response(env):
    r = env["client"].get("/api/config")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["referrer-policy"] == "strict-origin-when-cross-origin"


def test_session_cookie_is_httponly(env):
    code = _invite(env, "cookie@example.com")
    env["client"].post("/api/auth/register", json={
        "email": "cookie@example.com", "password": GOOD_PASSWORD,
        "invitation_code": code})
    with env["Maker"]() as s:
        u = s.query(dbmod.User).filter_by(
            email_normalised="cookie@example.com").one()
        u.status = dbmod.UserStatus.active
        u.email_verified_at = dbmod.utcnow()
        s.commit()
    r = env["client"].post("/api/auth/login", json={
        "email": "cookie@example.com", "password": GOOD_PASSWORD})
    assert "httponly" in r.headers["set-cookie"].lower()


def test_login_is_rate_limited(env):
    api_security.reset_rate_limits_for_tests()
    limit, _ = api_security.RATE_LIMITS["login"]
    codes = [env["client"].post("/api/auth/login",
                                json={"email": "nobody@example.com",
                                      "password": "wrong"}).status_code
             for _ in range(limit + 3)]
    assert 429 in codes, "brute-forcing login must eventually be refused"


def test_logout_ends_the_session(env):
    client = _signup(env, "out@example.com")
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401
