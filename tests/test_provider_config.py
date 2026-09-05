"""Provider credentials: presence may be reported, values never may.

FIRST-PARTY TEST.
"""

import os

import pytest

import provider_config as pc


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for var in pc.PROVIDERS.values():
        monkeypatch.delenv(var, raising=False)


def test_absent_provider_is_not_configured():
    assert pc.configured("llm") is False


def test_blank_value_counts_as_unconfigured(monkeypatch):
    """An empty variable is how a .env disables a provider. Reading it as
    configured would send traffic nowhere with a confusing error."""
    monkeypatch.setenv("LLM_API_KEY", "   ")
    assert pc.configured("llm") is False


def test_value_is_read_at_call_time_not_import(monkeypatch):
    """Rotating a key must be a restart, not a rebuild."""
    assert pc.configured("gemini") is False
    monkeypatch.setenv("GEMINI_API_KEY", "set-later")
    assert pc.configured("gemini") is True


def test_unknown_provider_is_not_configured():
    assert pc.configured("nonexistent") is False


# --------------------------------------------------------------------------- #
# the value must never escape
# --------------------------------------------------------------------------- #

# Prefixed FAKE so the committed-secret scanner recognises it as a
# placeholder. A guard that flags its own fixtures gets disabled.
SECRET = "gsk_FAKEthisIsNotARealValue0123456789abcd"


def test_status_never_contains_the_value(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", SECRET)
    blob = repr(pc.status())
    assert SECRET not in blob
    assert pc.status()["providers"]["llm"]["configured"] is True


def test_fingerprint_is_short_and_not_the_key(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", SECRET)
    fp = pc.fingerprint("llm")
    assert fp and len(fp) == 8
    assert fp not in SECRET and SECRET not in fp


def test_fingerprint_is_stable_and_distinguishes_keys(monkeypatch):
    """The point is letting an operator confirm two environments hold the same
    key without either printing it."""
    monkeypatch.setenv("LLM_API_KEY", SECRET)
    first = pc.fingerprint("llm")
    monkeypatch.setenv("LLM_API_KEY", SECRET)
    assert pc.fingerprint("llm") == first
    monkeypatch.setenv("LLM_API_KEY", SECRET + "different")
    assert pc.fingerprint("llm") != first


def test_fingerprint_is_absent_when_unconfigured():
    assert pc.fingerprint("llm") is None


# --------------------------------------------------------------------------- #
# features degrade rather than defaulting to a provider
# --------------------------------------------------------------------------- #

def test_feature_is_unavailable_without_any_provider():
    assert pc.feature_available("moment_selection") is False
    assert pc.feature_available("stock_footage") is False


def test_either_provider_satisfies_a_feature(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    assert pc.feature_available("moment_selection") is True


def test_unknown_feature_is_permitted():
    """A feature with no declared requirement is not silently disabled."""
    assert pc.feature_available("something_local") is True


# --------------------------------------------------------------------------- #
# file permissions
# --------------------------------------------------------------------------- #

def test_world_readable_env_file_is_flagged(tmp_path):
    env = tmp_path / ".env"
    env.write_text("LLM_API_KEY=x\n")
    os.chmod(env, 0o644)
    warning = pc.warn_on_insecure_env_file(str(env))
    assert warning and "chmod 600" in warning


def test_locked_down_env_file_is_not_flagged(tmp_path):
    env = tmp_path / ".env"
    env.write_text("LLM_API_KEY=x\n")
    os.chmod(env, 0o600)
    assert pc.warn_on_insecure_env_file(str(env)) is None


def test_missing_env_file_is_not_an_error(tmp_path):
    """Production supplies keys through the orchestrator; no file is correct."""
    assert pc.warn_on_insecure_env_file(str(tmp_path / "absent")) is None


def test_the_repo_env_file_is_not_group_or_world_readable():
    import pathlib
    repo_env = pathlib.Path(__file__).resolve().parent.parent / ".env"
    if not repo_env.exists():
        pytest.skip("no local .env")
    assert pc.warn_on_insecure_env_file(str(repo_env)) is None, \
        "the local .env holds live credentials and is readable by other users"


# --------------------------------------------------------------------------- #
# provider status is admin-only
# --------------------------------------------------------------------------- #

def test_public_config_does_not_expose_provider_status():
    """Which providers an operator wired up is not a customer's business, and
    a fingerprint is still more than they need."""
    import inspect

    import api_beta
    source = inspect.getsource(api_beta.get_config)
    assert "provider_config" not in source
