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
    "DEEPGRAM_API_KEY", "VOICE_PROVIDER", "DEEPGRAM_ENABLED",
    "DEEPGRAM_TTS_MODEL", "DEEPGRAM_TTS_SPEED", "DEEPGRAM_DISABLE_AFTER",
    "DEEPGRAM_MAX_CHARS_TOTAL", "DEEPGRAM_MAX_CHARS_DAILY",
    "DEEPGRAM_MAX_CHARS_USER_DAILY", "DEEPGRAM_MAX_CHARS_REQUEST",
    "DEEPGRAM_MAX_CHARS_JOB", "DEEPGRAM_MAX_COST_MICROS",
    "DEEPGRAM_COST_MICROS_PER_CHAR", "DEEPGRAM_BUDGET_MICROS_PER_CHAR",
    "DEEPGRAM_MAX_AUDIO_BYTES", "DEEPGRAM_TIMEOUT_SECONDS", "TTS_CACHE_TTL_HOURS",
    "STOCK_OPENVERSE_ENABLED", "STOCK_WIKIMEDIA_ENABLED",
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


@pytest.fixture(autouse=True)
def _test_mail_transport(monkeypatch):
    import recovery_mail
    outbox = {}
    monkeypatch.setattr(recovery_mail, "test_outbox", outbox, raising=False)
    monkeypatch.setattr(recovery_mail, "deliver", lambda email, token, purpose: outbox.__setitem__((email, purpose), token))
