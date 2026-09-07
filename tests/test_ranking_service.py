"""Ranking Video: migrated, and shipping without the licence-blocked part.

FIRST-PARTY TEST. Two blockers were recorded against this tool. Arbitrary URL
ingestion is resolved by routing sources through the YouTube-only validator.
Piper narration is not, so narration is dropped rather than the whole tool
being withheld — and the tests below pin that it cannot switch itself back on.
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
import ranking_service as rs
import storage

GOOD_PASSWORD = "correct-horse-battery-staple"
YT = "https://www.youtube.com/watch?v="
A, B, C = YT + "aaaaaaaaaaa", YT + "bbbbbbbbbbb", YT + "ccccccccccc"


# --------------------------------------------------------------------------- #
# sources are YouTube-only, not arbitrary URLs
# --------------------------------------------------------------------------- #

def test_valid_youtube_links_are_accepted_and_canonicalised():
    out = rs.clean_sources([YT + "aaaaaaaaaaa", "https://youtu.be/bbbbbbbbbbb"])
    assert out == [YT + "aaaaaaaaaaa", YT + "bbbbbbbbbbb"]


@pytest.mark.parametrize("bad", [
    "http://www.youtube.com/watch?v=aaaaaaaaaaa",      # not https
    "https://youtube.com.evil.example/watch?v=aaaaaaaaaaa",  # suffix attack
    "https://vimeo.com/12345678",
    "https://www.youtube.com/@somechannel",
    "https://www.youtube.com/playlist?list=PL123",
    "file:///etc/passwd",
    "http://169.254.169.254/latest/meta-data/",        # SSRF target
])
def test_non_youtube_and_hostile_urls_are_refused(bad):
    with pytest.raises(rs.RankingError):
        rs.clean_sources([bad, B])


def test_the_same_video_twice_is_refused():
    """Two links to one video is a ranking of one thing."""
    with pytest.raises(rs.RankingError):
        rs.clean_sources([YT + "aaaaaaaaaaa", "https://youtu.be/aaaaaaaaaaa"])


@pytest.mark.parametrize("urls", [[], [A], [A, B, C] * 3])
def test_source_count_is_bounded(urls):
    with pytest.raises(rs.RankingError):
        rs.clean_sources(urls)


def test_non_list_input_is_refused():
    with pytest.raises(rs.RankingError):
        rs.clean_sources("https://www.youtube.com/watch?v=aaaaaaaaaaa")


# --------------------------------------------------------------------------- #
# criterion
# --------------------------------------------------------------------------- #

def test_criterion_whitespace_is_collapsed():
    assert rs.clean_criterion("  most   surprising ") == "most surprising"


@pytest.mark.parametrize("bad", ["", "   ", None, 7])
def test_empty_criterion_is_refused(bad):
    with pytest.raises(rs.RankingError):
        rs.clean_criterion(bad)


def test_overlong_criterion_is_refused():
    with pytest.raises(rs.RankingError):
        rs.clean_criterion("x" * (rs.MAX_CRITERION_CHARS + 1))


# --------------------------------------------------------------------------- #
# narration stays off
# --------------------------------------------------------------------------- #

def test_narration_is_licence_blocked():
    assert rs.narration_blocker() is not None


def test_capability_says_narration_is_off_and_why():
    """A silent countdown should be expected, not a surprise."""
    cap = rs.describe_capability()
    assert cap["narration"]["available"] is False
    assert cap["narration"]["defaultOn"] is False
    assert "switched off" in cap["narration"]["voices"][0]["reason"]


def test_the_tool_itself_is_available(monkeypatch):
    """The point of dropping narration rather than the tool."""
    monkeypatch.setenv("LLM_API_KEY", "configured")
    assert rs.describe_capability()["available"] is True


def test_validation_records_narration_off(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "configured")
    clean = rs.validate_request(urls=[A, B], criterion="funniest")
    assert clean["narration"] is False


def test_worker_will_not_narrate_even_if_params_say_so(monkeypatch):
    """A job row can outlive the policy that created it, and params are
    persisted data. The worker re-checks rather than trusting them."""
    from types import SimpleNamespace
    with pytest.raises(rs.RankingError, match="Narration unavailable"):
        rs.run(None, SimpleNamespace(params={"urls": [A, B], "narration": True}), "/unused")


def test_ranking_pipeline_accepts_narrate_false():
    import inspect

    import ranking
    sig = inspect.signature(ranking.generate_ranking_short)
    assert sig.parameters["narrate"].default is True
    assert "narrate" in sig.parameters


# --------------------------------------------------------------------------- #
# pricing
# --------------------------------------------------------------------------- #

def test_cost_scales_with_sources():
    assert rs.credits_for(2) == 2 * rs.CREDITS_PER_SOURCE
    assert rs.credits_for(6) == 6 * rs.CREDITS_PER_SOURCE


def test_cost_is_never_zero():
    assert rs.credits_for(0) >= 1


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #

@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("LLM_API_KEY", "configured-for-test")
    api_security.reset_rate_limits_for_tests()
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'r.sqlite3'}",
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


def _signup(env, email="r@example.com", credits=100):
    with env["Maker"]() as s:
        _, code = accounts.create_invitation(s, email=email,
                                             initial_credits=credits)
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


def test_anonymous_cannot_reach_ranking(env):
    assert env["client"].post("/api/ranking/generate",
                              json={"urls": [A, B],
                                    "criterion": "x"}).status_code == 401
    assert env["client"].get("/api/ranking/capability").status_code == 401


def test_generate_creates_a_durable_job_and_reserves_credits(env):
    client = _signup(env)
    r = client.post("/api/ranking/generate",
                    json={"urls": [A, B], "criterion": "most surprising",
                          "idempotency_key": "rk-1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["job"]["kind"] == "ranking"
    assert body["creditsReserved"] == rs.credits_for(2)

    with env["Maker"]() as s:
        job = s.query(dbmod.Job).one()
        assert job.kind is dbmod.JobKind.ranking
        assert job.params["urls"] == [A, B]
        assert job.params["narration"] is False


def test_duplicate_idempotency_key_makes_one_job(env):
    client = _signup(env)
    body = {"urls": [A, B], "criterion": "funniest", "idempotency_key": "k"}
    first = client.post("/api/ranking/generate", json=body).json()
    second = client.post("/api/ranking/generate", json=body).json()
    assert first["job"]["id"] == second["job"]["id"]
    assert second["created"] is False
    with env["Maker"]() as s:
        assert s.query(dbmod.CreditReservation).count() == 1


def test_a_non_youtube_source_is_refused_and_charges_nothing(env):
    client = _signup(env)
    before = client.get("/api/entitlements").json()["creditsRemaining"]
    r = client.post("/api/ranking/generate",
                    json={"urls": [A, "https://vimeo.com/1"],
                          "criterion": "best"})
    assert r.status_code == 400
    assert client.get("/api/entitlements").json()["creditsRemaining"] == before
    with env["Maker"]() as s:
        assert s.query(dbmod.Job).count() == 0


def test_insufficient_credits_refuses_before_creating_a_job(env):
    client = _signup(env, email="poor@example.com", credits=1)
    r = client.post("/api/ranking/generate",
                    json={"urls": [A, B, C], "criterion": "best"})
    assert r.status_code == 402
    with env["Maker"]() as s:
        assert s.query(dbmod.Job).count() == 0


def test_another_user_cannot_see_the_job(env):
    a = _signup(env, "a@example.com")
    b = _signup(env, "b@example.com")
    job_id = a.post("/api/ranking/generate",
                    json={"urls": [A, B], "criterion": "x"}).json()["job"]["id"]
    assert b.get(f"/api/status/{job_id}").status_code == 404
    assert b.post(f"/api/jobs/{job_id}/cancel").status_code == 404


def test_worker_routes_ranking_jobs_to_the_ranking_service():
    import inspect

    import worker
    source = inspect.getsource(worker.dispatch_pipeline)
    assert "JobKind.ranking" in source and "run_tool_pipeline" in source
