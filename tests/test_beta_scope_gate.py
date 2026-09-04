"""The beta surface is an allow-list; everything else must be unreachable.

FIRST-PARTY TEST. Covers the boundary that keeps out-of-scope upstream
features (social publishing, public galleries, AI spokesperson, URL ingestion)
from being reachable by direct request even though their code still exists.
"""

import pytest

import beta_gate
import product_config


# --------------------------------------------------------------------------- #
# path normalisation
# --------------------------------------------------------------------------- #

def test_declared_template_and_real_id_normalise_alike():
    """A declared {job_id} and an actual uuid must collapse to the same key,
    otherwise every parameterised route would be refused."""
    declared = beta_gate._normalise("/api/status/{job_id}")
    actual = beta_gate._normalise(
        "/api/status/4d16b3db-c303-4f4a-8aca-12a35e3e9612")
    assert declared == actual == "/api/status/{id}"


def test_opaque_storage_ids_normalise():
    assert beta_gate._normalise("/api/clips/aGVsbG8td29ybGQtaWQ/download") == \
        "/api/clips/{id}/download"


def test_short_literal_segments_are_not_collapsed():
    """'download' and 'cancel' are literals, not ids — collapsing them would
    make the allow-list match far more than it declares."""
    assert beta_gate._normalise("/api/jobs/{job_id}/cancel") == \
        "/api/jobs/{id}/cancel"
    assert "cancel" in beta_gate._normalise("/api/jobs/abc-123/cancel")


# --------------------------------------------------------------------------- #
# the gate itself
# --------------------------------------------------------------------------- #

BLOCKED_IN_BETA = [
    ("POST", "/api/social/post"),
    ("GET", "/api/social/analytics"),
    ("GET", "/gallery"),
    ("GET", "/video/abc123def456ghi789"),
    ("POST", "/api/saasshorts/generate"),
    ("POST", "/api/saasshorts/analyze"),
    ("POST", "/api/thumbnail/generate"),
    ("POST", "/api/faceless/generate"),
    ("POST", "/api/ranking/generate"),
    ("POST", "/api/render"),
    ("POST", "/api/translate"),
    ("POST", "/api/hook"),
    ("POST", "/api/edit"),
    ("POST", "/api/clip/rerender"),
    ("GET", "/api/source/4d16b3db-c303-4f4a-8aca-12a35e3e9612"),
]

ALLOWED_IN_BETA = [
    ("GET", "/health"),
    ("GET", "/api/config"),
    ("POST", "/api/uploads"),
    ("POST", "/api/sources/youtube"),
    ("POST", "/api/process"),
    ("GET", "/api/status/4d16b3db-c303-4f4a-8aca-12a35e3e9612"),
]


@pytest.fixture(scope="module")
def client():
    from starlette.testclient import TestClient
    import app as app_module
    return TestClient(app_module.app)


@pytest.mark.parametrize("method,path", BLOCKED_IN_BETA)
def test_out_of_scope_routes_are_404(client, method, path):
    """404 rather than 403: a disabled feature should look like one that was
    never built, not like one the caller merely lacks rights to."""
    resp = client.request(method, path)
    assert resp.status_code == 404, (
        f"{method} {path} returned {resp.status_code}; it must be closed in "
        f"the beta")


@pytest.mark.parametrize("method,path", ALLOWED_IN_BETA)
def test_in_scope_routes_are_not_gated(client, method, path):
    """The gate must not be the thing rejecting an allowed route. Auth or
    validation may still reject it — 404 specifically would mean the gate ate
    a route the beta needs."""
    resp = client.request(method, path)
    assert resp.status_code != 404, (
        f"{method} {path} is in BETA_ALLOWED_ROUTES but the gate 404'd it")


def test_public_media_mounts_are_gone(client):
    """The upstream /videos and /thumbnails StaticFiles mounts served every
    tenant's output with no auth. They must not exist."""
    assert client.get("/videos/some-job-id/clip.mp4").status_code == 404
    assert client.get("/thumbnails/anything.jpg").status_code == 404


def test_no_public_static_mount_over_output_dir():
    import app as app_module
    mounted = [getattr(r, "path", "") for r in app_module.app.routes
               if r.__class__.__name__ == "Mount"]
    assert "/videos" not in mounted
    assert "/thumbnails" not in mounted


def test_beta_api_does_not_start_the_legacy_in_process_worker(monkeypatch):
    """Media processing belongs to worker.py, never the API lifespan."""
    import asyncio
    import app as app_module

    async def forbidden():
        raise AssertionError("legacy in-process worker started")

    monkeypatch.setattr(app_module, "process_queue", forbidden)

    async def exercise_lifespan():
        async with app_module.lifespan(app_module.app):
            pass

    asyncio.run(exercise_lifespan())


# --------------------------------------------------------------------------- #
# scope documentation stays honest
# --------------------------------------------------------------------------- #

def test_every_disabled_feature_has_a_stated_reason():
    for name, reason in product_config.BETA_DISABLED_FEATURES.items():
        assert reason and len(reason) > 15, f"{name} needs a real reason"


def test_arbitrary_url_ingestion_is_documented_as_disabled():
    assert "arbitrary_url_ingestion" in product_config.BETA_DISABLED_FEATURES
