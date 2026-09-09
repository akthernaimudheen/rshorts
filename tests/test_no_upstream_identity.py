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
    """The selected product name does not assert a legal operator identity.

    This used to pin the exact title string, which made renaming the product a
    test failure rather than a rename. What it is actually for is the sentence
    above: a product name is a name, and the title must not imply a registered
    company that does not exist yet.
    """
    import product_config
    html = (_built() / "index.html").read_text(encoding="utf-8")
    title = html.split("<title>", 1)[1].split("</title>", 1)[0]
    assert product_config.PRODUCT_NAME in title
    for claim in ("Inc", "Ltd", "LLC", "GmbH", "Limited", "Pty", "©"):
        assert claim not in title, f"title asserts a legal entity: {claim}"


def test_the_public_pages_carry_a_deliberate_robots_policy():
    """Not "is it noindex" - whether the policy is CHOSEN.

    The served page is rendered by `app`, which substitutes the policy from
    PUBLIC_INDEXING, so the built file carries the placeholder rather than an
    answer. A build that hardcoded one would be making the decision at build
    time for every deployment, which is how a staging robots policy reaches
    production.
    """
    html = (_built() / "index.html").read_text(encoding="utf-8")
    assert '<meta name="robots" content="__ROBOTS_POLICY__" />' in html
    assert "__SITE_ORIGIN__" in html, "canonical/og:url must be server-filled"


def test_indexing_is_off_unless_switched_on(monkeypatch):
    """Default off. The only public page today is a sign-in screen, and
    indexing a thin contentless URL under the product's own name is much
    harder to undo than to postpone."""
    import app as app_module
    monkeypatch.delenv("PUBLIC_INDEXING", raising=False)
    assert app_module._public_indexing() is False
    monkeypatch.setenv("PUBLIC_INDEXING", "true")
    assert app_module._public_indexing() is True


def test_robots_txt_does_not_pretend_to_be_the_exclusion_mechanism():
    """Cloudflare manages robots.txt for this zone and prepends its own
    `User-agent: * / Allow: /`. Google merges matching groups and resolves an
    equal-length Allow/Disallow conflict in favour of Allow, so the
    `Disallow: /` that used to live here never excluded anything. Exclusion is
    the noindex tag and authentication; this file must not claim otherwise."""
    robots = _built() / "robots.txt"
    if not robots.exists():
        return
    text = robots.read_text(encoding="utf-8")
    assert "Sitemap:" in text, "the sitemap has to be discoverable"
    body = "\n".join(line for line in text.splitlines()
                     if not line.lstrip().startswith("#"))
    assert "Disallow: /\n" not in body + "\n", (
        "a blanket Disallow here is inert behind Cloudflare's managed "
        "robots.txt and reads as protection that is not there")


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
