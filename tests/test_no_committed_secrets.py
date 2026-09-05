"""No credential may reach the repository, the logs, or a test fixture.

FIRST-PARTY TEST. Written after a real incident in this repository: a test
fixture used the first 36 characters of a live Groq key as sample data. It was
committed, and a truncated key is still a leaked key.

Three separate guarantees are checked here, because they fail independently:

1. Nothing that looks like a live credential is tracked by git.
2. `.env` is ignored and untracked.
3. Provider values are read from the environment at call time, never baked in.
"""

import os
import pathlib
import re
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent

# Patterns for live credentials. Deliberately shaped to miss obvious
# placeholders — a fixture must be able to say "gsk_EXAMPLEFAKE..." without
# tripping this, or people will just delete the test.
SECRET_PATTERNS = [
    ("Groq", re.compile(r"\bgsk_(?!EXAMPLE|FAKE|TEST|REDACTED)[A-Za-z0-9]{30,}")),
    ("Google", re.compile(r"\bAIza(?!SyD-1234|EXAMPLE|FAKE)[A-Za-z0-9_\-]{30,}")),
    ("Google OAuth", re.compile(r"\bAQ\.Ab8[A-Za-z0-9_\-]{20,}")),
    ("OpenAI", re.compile(r"\bsk-(?!EXAMPLE|FAKE|TEST)[A-Za-z0-9]{32,}")),
    ("Stripe", re.compile(r"\b(sk|rk)_live_[A-Za-z0-9]{20,}")),
    ("AWS", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
]

SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".mp4", ".webm", ".onnx",
                 ".pt", ".tflite", ".woff", ".woff2", ".ttf", ".ico", ".pdf"}


def _tracked_files():
    out = subprocess.run(["git", "ls-files"], cwd=REPO,
                         capture_output=True, text=True, check=True)
    return [line for line in out.stdout.splitlines() if line.strip()]


def test_no_live_credential_is_tracked_by_git():
    """The check that would have caught the incident."""
    findings = []
    for rel in _tracked_files():
        path = REPO / rel
        if path.suffix.lower() in SKIP_SUFFIXES or not path.is_file():
            continue
        if rel == "tests/test_no_committed_secrets.py":
            continue                      # this file names the patterns
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for label, pattern in SECRET_PATTERNS:
            for match in pattern.finditer(text):
                findings.append(f"{rel}: {label} credential "
                                f"({match.group()[:12]}…)")
    assert not findings, "live credentials in tracked files:\n" + \
        "\n".join(f"  {f}" for f in findings)


def test_env_file_is_ignored_and_untracked():
    assert ".env" not in _tracked_files(), ".env must never be committed"
    result = subprocess.run(["git", "check-ignore", ".env"], cwd=REPO,
                            capture_output=True, text=True)
    assert result.returncode == 0, ".env must be listed in .gitignore"


def test_preview_artefacts_are_ignored():
    """The local preview writes a database, private media and a credentials
    file. None of it belongs in the repository."""
    for candidate in ("preview.sqlite3", "preview_storage/x",
                      "local/preview_credentials.json"):
        result = subprocess.run(["git", "check-ignore", candidate], cwd=REPO,
                                capture_output=True, text=True)
        assert result.returncode == 0, f"{candidate} is not ignored"


# --------------------------------------------------------------------------- #
# keys must not reach logs
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("secret,label", [
    ("gsk_" + "a" * 40, "Groq"),
    ("AIza" + "b" * 35, "Google"),
    ("AQ.Ab8" + "c" * 30, "Google OAuth"),
])
def test_redaction_catches_every_provider_key_shape(secret, label):
    """job_errors.redact is what stands between a provider error and an
    operator log line."""
    import job_errors
    out = job_errors.redact(f"provider call failed: {secret}")
    assert secret not in out, f"{label} key survived redaction"


def test_redaction_is_applied_to_stored_internal_errors():
    """The worker must redact before writing internal_error, not rely on the
    reader to be careful."""
    import inspect

    import worker
    source = inspect.getsource(worker._fail)
    assert "job_errors.redact(" in source, \
        "worker._fail must redact before persisting internal_error"


# --------------------------------------------------------------------------- #
# server-side only
# --------------------------------------------------------------------------- #

def test_provider_keys_are_never_sent_to_the_browser():
    """No API response may carry a provider credential. The dashboard has no
    use for one, and anything it receives is readable by the customer."""
    import inspect

    import api_beta
    source = inspect.getsource(api_beta)
    for name in ("LLM_API_KEY", "GEMINI_API_KEY", "PEXELS_API_KEY",
                 "PIXABAY_API_KEY"):
        assert name not in source, \
            f"api_beta references {name}; provider keys stay server-side"


def test_frontend_bundle_carries_no_credential():
    dist = REPO / "dashboard" / "dist"
    if not (dist / "index.html").exists():
        pytest.skip("frontend not built")
    for path in dist.rglob("*"):
        if not path.is_file() or path.suffix.lower() in SKIP_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for label, pattern in SECRET_PATTERNS:
            assert not pattern.search(text), \
                f"{path.name} contains a {label} credential"


def test_provider_config_is_read_from_the_environment(monkeypatch):
    """Read at call time, so rotating a key is a restart rather than a
    rebuild, and so tests can clear it."""
    import worker
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert worker.llm_configured() is False
    monkeypatch.setenv("GEMINI_API_KEY", "set-at-runtime")
    assert worker.llm_configured() is True
