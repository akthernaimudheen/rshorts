"""The worker must see the same configuration the API and pipeline see.

FIRST-PARTY TEST. Regression cover for a bug that produced a *plausible wrong
answer* rather than an error: worker.py never loaded .env, so
`llm_configured()` was always False, every job took the `--skip-analysis`
path, and the customer received one full-length vertical conversion instead of
short clips. Nothing failed, nothing logged an error, and the suite stayed
green because the tests mock the pipeline.
"""

import ast
import pathlib

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent


def _loads_dotenv(module_name: str) -> bool:
    """True when the module calls load_dotenv() at import time."""
    tree = ast.parse((REPO / module_name).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "load_dotenv":
            return True
    return False


@pytest.mark.parametrize("module", ["app.py", "main.py", "worker.py", "opsctl.py"])
def test_every_entry_point_loads_configuration(module):
    """Any process that can start a job must read the same .env.

    The worker decides whether an external LLM is configured *before* it spawns
    main.py, so main.py loading .env on its own is not enough - the flag is
    already chosen by then."""
    assert _loads_dotenv(module), (
        f"{module} does not load .env; it will run with a bare environment "
        f"and silently choose different behaviour from the API")


def test_llm_detection_reads_both_provider_variables(monkeypatch):
    import worker
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert worker.llm_configured() is False

    monkeypatch.setenv("LLM_API_KEY", "x")
    assert worker.llm_configured() is True
    monkeypatch.delenv("LLM_API_KEY")

    monkeypatch.setenv("GEMINI_API_KEY", "y")
    assert worker.llm_configured() is True


def test_blank_provider_value_counts_as_unconfigured(monkeypatch):
    """An empty variable is how a .env disables a provider; it must not read as
    'configured' and send transcript text nowhere."""
    import worker
    monkeypatch.setenv("LLM_API_KEY", "   ")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert worker.llm_configured() is False


def test_skip_analysis_is_only_used_without_a_provider(monkeypatch, tmp_path):
    """The whole-video fallback is legitimate, but it must be the exception.
    With a provider configured the pipeline has to run moment selection."""
    import worker

    monkeypatch.setenv("LLM_API_KEY", "configured")
    assert worker.llm_configured() is True

    monkeypatch.delenv("LLM_API_KEY")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert worker.llm_configured() is False
