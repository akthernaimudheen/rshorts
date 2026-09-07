"""Health probes: liveness and readiness answer different questions.

FIRST-PARTY TEST.

Readiness returned 200 unconditionally until now. With Postgres hosted
elsewhere that is close to useless — a paused or unreachable database leaves
every real endpoint returning 500 while the monitor reports the service
healthy. These tests exist to stop it silently reverting to a constant.

The distinction being pinned:

  liveness   the process is running. Must NOT touch a dependency, so that a
             crash loop stays distinguishable from a broken database.
  readiness  this instance can serve a real request, which requires the
             database, so it must actually ask.
"""

import asyncio

import pytest
from starlette.testclient import TestClient

import app as app_module


@pytest.fixture()
def client():
    return TestClient(app_module.app)


@pytest.fixture(autouse=True)
def _clear_probe_cache():
    """Reset both the cached verdict and any in-flight probe.

    The in-flight future matters as much as the cache: a probe left stuck by
    the hang test below is deliberately reused rather than queued behind, so
    without clearing it here the next test observes that stuck probe instead
    of its own.
    """
    def reset():
        # The pool has a single worker on purpose, so a probe still running
        # from a previous test blocks the next one from starting at all. That
        # is the intended production behaviour — while a probe is stuck the
        # service is genuinely unready — but between tests it has to drain.
        inflight = app_module._probe_inflight
        if inflight is not None:
            try:
                inflight.result(timeout=10)
            except Exception:
                pass
        app_module._ready_state.update(checked=0.0, ok=False, reason="reset")
        app_module._probe_inflight = None
    reset()
    yield
    reset()


# --------------------------------------------------------------------------- #
# liveness
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("path", ["/health", "/health/live"])
def test_liveness_is_ok(client, path):
    r = client.get(path)
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


@pytest.mark.parametrize("path", ["/health", "/health/live"])
def test_liveness_survives_a_dead_database(client, path, monkeypatch):
    """The whole point of a separate liveness probe. If a dead database also
    failed liveness, an orchestrator would kill and restart a perfectly good
    process, repeatedly, while the real fault was elsewhere."""
    def explode():
        raise RuntimeError("database is gone")
    monkeypatch.setattr(app_module, "_probe_database", explode)

    r = client.get(path)
    assert r.status_code == 200


def test_health_live_is_actually_registered():
    """It was allow-listed for months while returning 404, because the route
    table test exempted the health paths from its implementation check."""
    paths = {getattr(r, "path", "") for r in app_module.app.routes}
    assert "/health/live" in paths


# --------------------------------------------------------------------------- #
# readiness
# --------------------------------------------------------------------------- #

def test_ready_when_the_database_answers(client, monkeypatch):
    monkeypatch.setattr(app_module, "_probe_database", lambda: None)
    r = client.get("/health/ready")
    assert r.status_code == 200
    assert r.json()["status"] == "ready"


def test_unready_when_the_database_raises(client, monkeypatch):
    def explode():
        raise RuntimeError("connection refused")
    monkeypatch.setattr(app_module, "_probe_database", explode)

    r = client.get("/health/ready")
    assert r.status_code == 503
    assert r.json()["status"] == "unready"


def test_unready_when_the_database_hangs(client, monkeypatch):
    """A hung database must fail the probe, not hang it. A probe that never
    answers reads to most monitors as a timeout on the whole service, and to
    an orchestrator as a reason to kill a process that is fine."""
    import time as _time

    def hang():
        _time.sleep(1.5)
    monkeypatch.setattr(app_module, "_probe_database", hang)
    monkeypatch.setattr(app_module, "_READY_TIMEOUT", 0.25)

    started = _time.monotonic()
    r = client.get("/health/ready")
    elapsed = _time.monotonic() - started

    assert r.status_code == 503
    assert "timeout" in r.json()["reason"]
    assert elapsed < 3, f"probe took {elapsed:.1f}s; it must not wait for the DB"


def test_failure_reason_never_leaks_connection_details(client, monkeypatch):
    """This endpoint is unauthenticated. Driver errors routinely carry the DSN,
    which carries the password."""
    def explode():
        raise RuntimeError(
            "could not connect to postgresql://postgres.abc:hunter2@db.example.com:5432/postgres")
    monkeypatch.setattr(app_module, "_probe_database", explode)

    body = client.get("/health/ready").text
    assert "hunter2" not in body
    assert "postgresql://" not in body
    assert "db.example.com" not in body
    assert "RuntimeError" in body      # the type is useful and safe


def test_draining_reports_unready_without_asking_the_database(client, monkeypatch):
    """While draining the answer is already known, so the probe should not
    spend a query establishing it."""
    calls = []
    monkeypatch.setattr(app_module, "_probe_database",
                        lambda: calls.append(1))
    monkeypatch.setattr(app_module, "_stopping", True)
    try:
        r = client.get("/health/ready")
    finally:
        monkeypatch.setattr(app_module, "_stopping", False)

    assert r.status_code == 503
    assert r.json()["status"] == "stopping"
    assert calls == []


def test_the_probe_is_cached(client, monkeypatch):
    """A monitor on a one-second interval must not become one query per
    second against a pooled connection."""
    calls = []
    monkeypatch.setattr(app_module, "_probe_database",
                        lambda: calls.append(1))
    monkeypatch.setattr(app_module, "_READY_TTL", 30.0)

    for _ in range(5):
        assert client.get("/health/ready").status_code == 200

    assert len(calls) == 1, f"expected 1 database probe, got {len(calls)}"


def test_recovery_is_noticed_once_the_cache_expires(client, monkeypatch):
    """Unready must not be sticky — the service has to be able to come back."""
    state = {"broken": True}

    def probe():
        if state["broken"]:
            raise RuntimeError("down")

    monkeypatch.setattr(app_module, "_probe_database", probe)
    monkeypatch.setattr(app_module, "_READY_TTL", 0.0)

    assert client.get("/health/ready").status_code == 503
    state["broken"] = False
    assert client.get("/health/ready").status_code == 200
