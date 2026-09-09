"""Customer-facing surfaces must not carry upstream legal identity.

FIRST-PARTY TEST. Upstream attribution belongs in LICENSE and
THIRD_PARTY_NOTICES.md. It must not appear as our product name, our domain,
our privacy policy or our terms.

This is smoke-test criterion 8, kept as a regression test so re-enabling the
upstream SEO plugin or restoring the old entry point fails loudly.
"""

import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
DIST = REPO / "dashboard" / "dist"

# Names/domains that must not appear in anything a customer is served.
UPSTREAM_MARKERS = ["openshorts", "openshorts.app", "mutonby"]

# Files where upstream attribution is REQUIRED to remain.
ATTRIBUTION_ALLOWED = {"LICENSE", "THIRD_PARTY_NOTICES.md"}


def _built():
    if not (DIST / "index.html").exists():
        pytest.skip("frontend not built; run `npm run build` in dashboard/")
    return DIST


def test_served_index_has_no_upstream_identity():
    html = (_built() / "index.html").read_text(encoding="utf-8").lower()
    for marker in UPSTREAM_MARKERS:
        assert marker not in html, f"index.html still references {marker!r}"


def test_no_built_asset_references_upstream():
    for path in _built().rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".html", ".js", ".css", ".txt", ".json"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore").lower()
        for marker in UPSTREAM_MARKERS:
            assert marker not in text, \
                f"{path.relative_to(DIST)} still references {marker!r}"


def test_no_upstream_legal_pages_are_shipped():
    """The upstream SEO plugin emitted privacy.html, terms.html,
    aviso-legal.html and competitor comparison pages. Serving those would be
    presenting someone else's legal text as ours."""
    forbidden = {"privacy.html", "terms.html", "aviso-legal.html",
                 "privacidad.html", "terminos.html", "legal-notice.html",
                 "alternatives.html", "mcp.html"}
    shipped = {p.name for p in _built().rglob("*.html")}
    assert not (shipped & forbidden), \
        f"upstream legal/marketing pages present: {sorted(shipped & forbidden)}"


def test_index_title_uses_owner_selected_product_name():
    """The selected product name does not assert a legal operator identity."""
    html = (_built() / "index.html").read_text(encoding="utf-8")
    assert "<title>rshorts · Private beta</title>" in html


def test_beta_is_not_indexable():
    robots = _built() / "robots.txt"
    if robots.exists():
        assert "Disallow: /" in robots.read_text(encoding="utf-8")


def test_placeholders_are_still_flagged_as_unresolved():
    """product_config must report the bracketed values so a readiness check can
    refuse an unconfigured production start."""
    import product_config
    unresolved = product_config.unresolved_placeholders()
    assert "LEGAL_OPERATOR_NAME" in unresolved
    assert "PRODUCT_NAME" not in unresolved
    # Resolved, not any particular word. This used to pin the brand itself,
    # which made renaming the product a test failure rather than a rename.
    # What the check is for is that the name is a real one and not a bracketed
    # placeholder left over from the upstream strip.
    assert product_config.PRODUCT_NAME
    assert not product_config.PRODUCT_NAME.startswith("[")


def test_license_still_credits_upstream():
    """Removing upstream branding must not remove upstream's MIT notice."""
    text = (REPO / "LICENSE").read_text(encoding="utf-8")
    assert "OpenShorts" in text, "upstream copyright notice must be retained"
    assert "MIT" in text
