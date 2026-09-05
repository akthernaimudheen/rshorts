"""AI Shorts stays closed, and its routes are not merely gated — they are gone.

FIRST-PARTY TEST. This is the one tool of the three that should not be
migrated. It is blocked on three independent grounds, any one of which is
sufficient, and they are recorded so a future reader does not mistake
"disabled" for "not got round to it".

Defence in depth is the point here: the scope gate 404s these paths, but a
route that is never registered cannot be exposed by an allow-list edit, and
these particular routes spend money at fal.ai and ElevenLabs on every call.
"""

import pytest

import product_config

GATE = "ai_spokesperson"


def test_the_blocker_is_recorded_machine_readably():
    entry = product_config.LICENCE_BLOCKED_FEATURES.get(GATE)
    assert entry, "AI Shorts must have an explicit recorded blocker"
    assert entry["unblock"], "a blocker must say how to clear it"
    assert "product" in entry["owner"]


@pytest.mark.parametrize("term", ["scope", "fal.ai", "ElevenLabs", "likeness"])
def test_every_distinct_blocker_is_named(term):
    """Three independent reasons. Clearing one does not clear the tool, so all
    three have to be written down."""
    blocker = product_config.LICENCE_BLOCKED_FEATURES[GATE]["blocker"]
    assert term.lower() in blocker.lower()


def test_the_cost_problem_is_stated_not_implied():
    """Per-video provider cost in a beta with no billing means every job is an
    unpriced loss. That is a commercial blocker, not a technical one, and it is
    the easiest of the three to forget."""
    blocker = product_config.LICENCE_BLOCKED_FEATURES[GATE]["blocker"]
    assert "per-video" in blocker


# --------------------------------------------------------------------------- #
# the routes are unregistered, not just gated
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def paths():
    import app as app_module
    return [getattr(r, "path", "") or "" for r in app_module.app.routes]


def test_no_saasshorts_route_is_registered(paths):
    leftover = [p for p in paths if "saasshorts" in p]
    assert not leftover, f"AI Shorts routes still registered: {leftover}"


def test_no_public_gallery_route_is_registered(paths):
    """The public gallery published customer video on an unauthenticated page."""
    assert "/gallery" not in paths
    assert not [p for p in paths if p.startswith("/video/")]


def test_ai_shorts_is_still_listed_as_out_of_scope():
    assert GATE in product_config.BETA_DISABLED_FEATURES


def test_no_saasshorts_path_is_allow_listed():
    for entry in product_config.BETA_ALLOWED_ROUTES:
        assert "saasshorts" not in entry, f"allow-listed: {entry}"


def test_the_pipeline_code_still_imports():
    """Unregistering a route must not delete the module. If the three blockers
    are ever cleared, the work is wiring, not rewriting."""
    import saasshorts
    assert hasattr(saasshorts, "generate_scripts")
