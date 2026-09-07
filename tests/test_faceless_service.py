"""Faceless Video: migrated into the protected architecture, held by a licence gate.

FIRST-PARTY TEST. The architecture is real and tested; the tool stays closed
because Piper TTS is GPL-3.0-or-later and its voice models are separately
licensed. Working code is not permission to sell.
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
import faceless_service as fs
import product_config
import storage

GOOD_PASSWORD = "correct-horse-battery-staple"


# --------------------------------------------------------------------------- #
# the licence gate
# --------------------------------------------------------------------------- #

def test_faceless_is_licence_blocked():
    blocker = fs.licence_blocker()
    assert blocker is not None
    assert "GPL" in blocker["blocker"]
    assert blocker["owner"] == "legal"


def test_capability_reports_the_licence_reason_not_a_vague_outage():
    """A user told 'temporarily unavailable' will retry forever."""
    cap = fs.describe_capability()
    assert cap["available"] is False
    assert cap["reason"] == "voice"
    assert "switched off" in cap["voices"][0]["reason"]
    assert cap["voices"][0]["commercialStatus"] == "unverified"


def test_validation_refuses_even_with_every_provider_configured(monkeypatch):
    """The gate is unconditional and checked first, so 'disabled' cannot
    quietly become 'shipped' the day someone sets an API key."""
    for var in ("LLM_API_KEY", "GEMINI_API_KEY", "PEXELS_API_KEY"):
        monkeypatch.setenv(var, "configured")
    with pytest.raises(fs.FacelessError) as exc:
        fs.validate_request(topic="why the sky is blue", beats=5, voice="amy")
    assert "switched off" in str(exc.value)


def test_the_gate_lives_in_config_not_in_a_docstring():
    """Machine-readable, so a reviewer can enumerate what is blocked."""
    assert "faceless_video" in product_config.LICENCE_BLOCKED_FEATURES
    entry = product_config.LICENCE_BLOCKED_FEATURES["faceless_video"]
    assert entry["unblock"], "a blocker must say how to clear it"


# --------------------------------------------------------------------------- #
# input handling (holds regardless of the gate)
# --------------------------------------------------------------------------- #

def test_topic_is_stripped_of_control_characters():
    assert "\x00" not in fs.clean_topic("why\x00 the sky\x07 is blue")


def test_topic_whitespace_is_collapsed():
    assert fs.clean_topic("  why   the    sky  ") == "why the sky"


@pytest.mark.parametrize("bad", ["", "   ", "\x00\x01", None, 42])
def test_empty_or_non_string_topic_is_refused(bad):
    with pytest.raises(fs.FacelessError):
        fs.clean_topic(bad)


def test_overlong_topic_is_refused_not_silently_truncated():
    """Silent truncation would send a different prompt than the user wrote."""
    with pytest.raises(fs.FacelessError):
        fs.clean_topic("x" * (fs.MAX_TOPIC_CHARS + 1))


@pytest.mark.parametrize("value,expected", [
    (1, fs.MIN_BEATS), (5, 5), (99, fs.MAX_BEATS),
    ("bad", 5), (None, 5),
])
def test_beats_are_clamped_to_the_supported_range(value, expected):
    assert fs.clamp_beats(value) == expected


def test_cost_scales_with_beats_and_is_never_free():
    assert fs.credits_for(3) == 3 * fs.CREDITS_PER_BEAT
    assert fs.credits_for(8) == 8 * fs.CREDITS_PER_BEAT
    assert fs.credits_for(0) >= 1


def test_only_installed_voices_are_offered(monkeypatch):
    """Offering a voice whose model was never downloaded produces a job that
    fails after credits are reserved."""
    import faceless_local
    monkeypatch.setattr(faceless_local, "VOICES",
                        {"ghost": "does-not-exist.onnx"}, raising=False)
    assert "ghost" not in fs.available_voices()


# --------------------------------------------------------------------------- #
# the API refuses too
# --------------------------------------------------------------------------- #

@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    api_security.reset_rate_limits_for_tests()
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'f.sqlite3'}",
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
        yield {"app": app_module.app, "Maker": Maker,
               "client": TestClient(app_module.app)}
    finally:
        app_module.app.dependency_overrides.clear()
        storage.reset_backend_for_tests(None)


def _signup(env, email="f@example.com"):
    with env["Maker"]() as s:
        _, code = accounts.create_invitation(s, email=email,
                                             initial_credits=100)
        s.commit()
    c = TestClient(env["app"])
    r = c.post("/api/auth/register", json={"email": email,
                                           "password": GOOD_PASSWORD,
                                           "invitation_code": code})
    c.post("/api/auth/verify-email",
           json={"token": __import__('recovery_mail').test_outbox[(email, 'verify')]})
    login = c.post("/api/auth/login", json={"email": email,
                                            "password": GOOD_PASSWORD})
    c.headers.update({"X-CSRF-Token": login.json()["csrfToken"]})
    return c


def test_anonymous_cannot_reach_the_faceless_endpoints(env):
    assert env["client"].post("/api/faceless/generate",
                              json={"topic": "x"}).status_code == 401
    assert env["client"].get("/api/faceless/capability").status_code == 401


def test_generate_refuses_and_charges_nothing(env):
    """The important half: a blocked tool must not take the money first."""
    client = _signup(env)
    before = client.get("/api/entitlements").json()["creditsRemaining"]

    r = client.post("/api/faceless/generate",
                    json={"topic": "why the sky is blue", "beats": 5,
                          "voice": "amy"})
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_request"

    after = client.get("/api/entitlements").json()
    assert after["creditsRemaining"] == before
    assert after["creditsHeld"] == 0
    with env["Maker"]() as s:
        assert s.query(dbmod.Job).count() == 0
        assert s.query(dbmod.CreditReservation).count() == 0


def test_capability_endpoint_tells_a_signed_in_user_why(env):
    client = _signup(env)
    body = client.get("/api/faceless/capability").json()
    assert body["available"] is False and body["reason"] == "voice"


# --------------------------------------------------------------------------- #
# the durable plumbing is in place for when the gate lifts
# --------------------------------------------------------------------------- #

def test_job_kind_discriminator_exists():
    assert dbmod.JobKind.faceless.value == "faceless"


def test_a_faceless_job_can_be_enqueued_without_a_source_asset(env):
    """Faceless has no upload to own, so source_asset_id must be optional -
    everything else (durability, credits, retention) is unchanged."""
    import jobqueue
    with env["Maker"]() as s:
        u = dbmod.User(email="k@example.com", email_normalised="k@example.com",
                       password_hash="x", status=dbmod.UserStatus.active)
        s.add(u)
        s.commit()
        entitlements.grant_credits(s, user_id=u.id, credits=10, reason="t")
        job, created = jobqueue.enqueue(s, user_id=u.id,
                                        kind=dbmod.JobKind.faceless,
                                        params={"topic": "t", "beats": 3})
        entitlements.reserve(s, user_id=u.id, job_id=job.id, credits=3)
        s.commit()
        assert created and job.kind is dbmod.JobKind.faceless
        assert job.source_asset_id is None
        assert entitlements.balance(s, u.id) == 7


def test_worker_routes_faceless_jobs_to_the_faceless_service():
    """One dispatch point, so a new tool inherits validation, promotion,
    settlement and retention rather than reimplementing them."""
    import inspect

    import worker
    source = inspect.getsource(worker.dispatch_pipeline)
    assert "JobKind.faceless" in source
    assert "run_tool_pipeline" in source


def test_private_amy_request_is_durable_and_idempotent(env, monkeypatch):
    import voice_config
    monkeypatch.setenv("LLM_API_KEY", "configured")
    monkeypatch.setattr(voice_config, "voice_refusal", lambda voice: None)
    client = _signup(env)
    body = {"topic": "Sunset", "beats": 3, "voice": "amy", "idempotency_key": "faceless-once"}
    first = client.post("/api/faceless/generate", json=body)
    assert first.status_code == 200
    again = client.post("/api/faceless/generate", json=body)
    assert again.json()["created"] is False
    with env["Maker"]() as session:
        assert session.query(dbmod.Job).count() == 1
        assert session.query(dbmod.CreditReservation).one().credits == 3
        assert session.query(dbmod.Job).one().params["voice"] == "amy"


def test_credit_reset_cannot_shadow_password_reset_schema():
    import api_beta
    assert set(api_beta.ResetBody.model_fields) == {"token", "new_password"}
    assert "target_credits" in api_beta.CreditResetBody.model_fields


def test_member_cannot_reset_credits(env):
    client = _signup(env)
    assert client.post("/api/admin/credits/reset-self").status_code == 403
    assert client.post("/api/admin/credits/reset", json={"user_id": "anything"}).status_code == 403


def test_admin_reset_requires_csrf_and_handles_unknown_user(env):
    with env["Maker"]() as session:
        accounts.bootstrap_admin(session, email="admin@example.com", password=GOOD_PASSWORD)
        session.commit()
    client = TestClient(env["app"])
    login = client.post("/api/auth/login", json={"email": "admin@example.com", "password": GOOD_PASSWORD})
    assert login.status_code == 200
    assert client.post("/api/admin/credits/reset-self").status_code == 403
    client.headers.update({"X-CSRF-Token": login.json()["csrfToken"]})
    reset = client.post("/api/admin/credits/reset-self")
    assert reset.status_code == 200 and reset.json()["balance"] == 200
    assert client.post("/api/admin/credits/reset-self").json()["granted"] == 0
    assert client.post("/api/admin/credits/reset", json={"user_id": "unknown"}).status_code == 404
