import os
import sys

import pytest

# Make the repo root importable so tests can import the app modules directly.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Tests always run the app in self-host (BYOK) mode. app.py freezes
# BILLING_ENABLED at import time and load_dotenv never overrides an existing
# variable, so this must be set here — before any test module imports app — or
# the suite's behavior would depend on the developer's personal .env.
os.environ["BILLING_ENABLED"] = "0"
os.environ["PYTHON_DOTENV_DISABLED"] = "1"

# Provider credentials must not leak from the developer's .env into the suite.
# Two concrete reasons: a test asserting the documented no-key placeholder
# failed only on machines that happened to have a live key exported, and any
# test that slipped past its HTTP stub would spend the owner's quota against a
# real endpoint. Cleared here, before any module import, so module-level
# clients construct with the empty value.
_PROVIDER_ENV = [
    "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL",
    "GEMINI_API_KEY", "GEMINI_MODEL",
    "PEXELS_API_KEY", "PIXABAY_API_KEY",
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
    "PIPER_ENABLED", "PIPER_BINARY", "PIPER_VOICES_DIR",
    "PIPER_DEFAULT_VOICE", "VOICE_COMMERCIAL_CLEARANCE",
]
for _name in _PROVIDER_ENV:
    os.environ.pop(_name, None)

# Tests never talk to production storage, and default to the local backend.
os.environ.setdefault("STORAGE_BACKEND", "local")
os.environ.setdefault("APP_ENV", "development")


@pytest.fixture(autouse=True)
def _no_provider_credentials(monkeypatch):
    """Keep provider variables cleared for every test, including any a previous
    test set. Autouse so no individual test has to remember."""
    for name in _PROVIDER_ENV:
        monkeypatch.delenv(name, raising=False)
