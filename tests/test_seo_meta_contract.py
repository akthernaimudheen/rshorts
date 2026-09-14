"""The server swaps the home page's meta description for each public page's own
by matching the exact sentence in dashboard/index.html. Change one without the
other and every page silently keeps the home description - which happened once
already. This keeps the two in step without needing a built dashboard."""

import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_the_description_pattern_matches_the_shipped_index():
    app_source = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    index = open(os.path.join(ROOT, "dashboard", "index.html"), encoding="utf-8").read()
    line = next(l for l in app_source.splitlines()
                if "f'content=\"{desc}\"'" in l and "Premium AI Video Generator" not in l)
    pattern = re.search(r"re\.sub\(r'(.+?)', f'content=", line).group(1)
    assert re.search(pattern, index), "app.py's description pattern no longer matches dashboard/index.html"


def test_the_seo_fallback_makes_no_speed_or_clone_claims():
    app_source = open(os.path.join(ROOT, "app.py"), encoding="utf-8").read()
    start = app_source.index("def _seo_fallback_content")
    body = app_source[start:app_source.index("def _page(", start)]
    for claim in ("in Seconds", "voice clone", "instantly"):
        assert claim not in body, claim
    assert " '<section><h2>How {name} Works" not in body, "missing f-prefix renders a literal {name}"
