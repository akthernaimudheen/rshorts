"""The route table itself is an invariant.

FIRST-PARTY TEST. Phase 2 relied on Starlette matching in registration order to
keep legacy endpoints hidden behind the beta router. That is fragile: reordering
an import would silently re-expose an unauthenticated, non-tenant-scoped
handler at a path the beta already owns. Phase 3 unregistered those routes;
this test is what stops them coming back.
"""

import collections

import pytest

import product_config


@pytest.fixture(scope="module")
def routes():
    import app as app_module
    out = []
    for r in app_module.app.routes:
        path = getattr(r, "path", None)
        methods = getattr(r, "methods", None) or set()
        endpoint = getattr(r, "endpoint", None)
        if not path or not methods:
            continue
        for m in methods:
            if m in ("HEAD", "OPTIONS"):
                continue
            out.append((m, path, endpoint))
    return out


def test_no_duplicate_method_and_path(routes):
    """Two handlers for one method+path means one of them is unreachable, and
    which one depends on import order."""
    seen = collections.defaultdict(list)
    for method, path, endpoint in routes:
        seen[(method, path)].append(
            f"{getattr(endpoint, '__module__', '?')}."
            f"{getattr(endpoint, '__name__', '?')}")

    dupes = {k: v for k, v in seen.items() if len(v) > 1}
    assert not dupes, (
        "duplicate route registrations:\n" +
        "\n".join(f"  {m} {p} -> {handlers}" for (m, p), handlers in dupes.items()))


@pytest.mark.parametrize("method,path", [
    ("GET", "/api/config"),
    ("POST", "/api/uploads"),
    ("DELETE", "/api/uploads/{upload_id}"),
    ("POST", "/api/process"),
    ("GET", "/api/status/{job_id}"),
])
def test_beta_router_owns_the_shared_paths(routes, method, path):
    """Every path the beta and the legacy app both defined must now resolve to
    api_beta, which is the implementation with auth and ownership checks."""
    owners = [getattr(e, "__module__", "?")
              for m, p, e in routes if m == method and p == path]
    assert owners == ["api_beta"], f"{method} {path} owned by {owners}"


def test_legacy_upload_put_is_unregistered(routes):
    """The two-step presign/PUT upload flow is not part of the beta."""
    assert not [1 for m, p, _ in routes
                if m == "PUT" and p == "/api/uploads/{upload_id}"]


def test_allow_list_has_no_route_without_an_implementation(routes):
    """A declared route with nothing behind it is a promise the API cannot
    keep, and hides a 404 that looks like a gate refusal."""
    registered = set()
    for method, path, _ in routes:
        registered.add((method, path))

    missing = []
    for entry in product_config.BETA_ALLOWED_ROUTES:
        method, _, path = entry.partition(" ")
        method, path = method.strip().upper(), path.strip()
        if path in ("/health", "/health/live", "/health/ready"):
            continue          # provided by the legacy health handlers
        if (method, path) not in registered:
            missing.append(entry)

    assert not missing, f"allow-listed but unimplemented: {sorted(missing)}"


def test_reusable_pipeline_functions_survived_route_removal():
    """Unregistering a route must not delete the processing code behind it —
    the worker calls into these."""
    import app as app_module
    for name in ["process_endpoint", "get_status", "create_upload",
                 "_job_error_text"]:
        assert hasattr(app_module, name), \
            f"app.{name} was removed; only its HTTP registration should have been"


def test_no_public_static_mounts(routes):
    import app as app_module
    mounts = [getattr(r, "path", "") for r in app_module.app.routes
              if r.__class__.__name__ == "Mount"]
    assert "/videos" not in mounts and "/thumbnails" not in mounts
