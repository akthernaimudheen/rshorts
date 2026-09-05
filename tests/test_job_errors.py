"""Failure classification and error redaction.

FIRST-PARTY TEST. Replaces tests/test_job_error_text.py, which imported
`cloud.alerts._classify_failure` from the deleted package. The half of that
file which exercised `app._job_error_text` is kept verbatim in intent, because
that function survives and the worker uses it to pull a real error out of a
pipeline log. The classification half is rewritten against job_errors.py, which
answers a different question: the old code decided which subsystem to page
about, this decides whether to retry and what the customer may be told.
"""

import pytest

import job_errors


# --------------------------------------------------------------------------- #
# pulling the real error out of a log (retained behaviour, app._job_error_text)
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def app_module():
    import app
    return app


def test_the_error_wins_over_trailing_render_noise(app_module):
    """The noise that follows a failure used to win simply by being last."""
    logs = [
        "🤖  Analyzing with Gemini (2-pass: score → detail)...",
        "   Built 5 scoring window(s).",
        "❌ Gemini Error: Gemini returned an empty response body.",
        "🚀 Reframe engine v2 (ffmpeg-native render)",
        "🎬 Scene engine: TransNetV2 — 67 scenes",
        "Process failed with exit code 1",
    ]
    text = app_module._job_error_text(logs)
    assert "Gemini" in text


def test_falls_back_to_the_tail_when_nothing_looks_like_an_error(app_module):
    logs = [f"line {i}" for i in range(20)]
    assert app_module._job_error_text(logs) == \
        " ".join(f"line {i}" for i in range(10, 20))


def test_keeps_only_the_most_recent_errors(app_module):
    logs = [f"❌ error {i}" for i in range(12)]
    out = app_module._job_error_text(logs)
    assert "❌ error 11" in out and "❌ error 0" not in out


# --------------------------------------------------------------------------- #
# retry decision
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text", [
    "❌ NO_AUDIO: This video has no audio track.",
    "moov atom not found",
    "Invalid data found when processing input",
    "video is too short",
    "empty transcript",
])
def test_permanent_failures_are_not_retried(text):
    """Retrying these burns the customer's time to reach the same answer."""
    assert job_errors.is_retryable(text) is False


@pytest.mark.parametrize("text", [
    "LLM server 429 from https://api.groq.com",
    "HTTP Error 503: Service Unavailable",
    "Gemini returned an empty response body",
    "operation timed out",
    "Connection reset by peer",
    "Killed: out of memory",
])
def test_transient_failures_are_retried(text):
    assert job_errors.is_retryable(text) is True


def test_unrecognised_failures_default_to_retryable():
    """An unknown failure is more often a blip than a property of the file, and
    the attempt cap stops it looping forever."""
    assert job_errors.is_retryable("something nobody has seen before") is True


def test_classification_returns_a_stable_code():
    code, kind, _ = job_errors.classify("❌ NO_AUDIO: no audio track")
    assert code == "no_audio" and kind == job_errors.PERMANENT


def test_youtube_bot_challenge_is_actionable_and_not_retried():
    raw = "ERROR: Sign in to confirm you’re not a bot"
    code, kind, message = job_errors.classify(raw)

    assert code == "youtube_access_blocked"
    assert kind == job_errors.PERMANENT
    assert "upload the video file" in message.lower()
    assert job_errors.is_retryable(raw) is False


# --------------------------------------------------------------------------- #
# what the customer is told
# --------------------------------------------------------------------------- #

def test_message_stops_promising_a_retry_once_attempts_are_gone():
    text = "HTTP Error 503"
    assert "retry" in job_errors.user_message(text, attempts_remaining=True).lower()
    final = job_errors.user_message(text, attempts_remaining=False)
    assert "retry" not in final.lower()
    assert "credits" in final.lower()


def test_permanent_message_explains_the_actual_problem():
    msg = job_errors.user_message("❌ NO_AUDIO: no audio track")
    assert "audio" in msg.lower()


@pytest.mark.parametrize("raw", [
    "Traceback (most recent call last): File \"/srv/app/main.py\", line 412",
    "ffmpeg -i /root/projects/shortsmith/output/abc/source.mp4 failed",
    "Authorization: Bearer gsk_EXAMPLEFAKEKEYNOTREAL000",
])
def test_user_message_never_echoes_the_raw_failure(raw):
    """The mapping is a closed set of sentences; nothing from the log reaches
    the customer verbatim."""
    msg = job_errors.user_message(raw)
    assert "/srv" not in msg and "/root" not in msg
    assert "Traceback" not in msg and "gsk_" not in msg
    assert msg in {m for _, _, m, _ in job_errors._RULES} | {
        job_errors.DEFAULT[2], job_errors.DEFAULT_FINAL[2]}


# --------------------------------------------------------------------------- #
# redaction of operator-facing text
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("secret", [
    "gsk_EXAMPLEFAKEKEYNOTREAL000000000000",
    "sk_live_abcdef1234567890",
    "AIzaSyD-1234567890abcdefghij",
])
def test_provider_keys_are_redacted_from_internal_errors(secret):
    """internal_error is never shown to a user, but a support engineer pasting
    it into a ticket should not be leaking a key."""
    out = job_errors.redact(f"request failed with {secret} in header")
    assert secret not in out and "[redacted-key]" in out


def test_authorization_headers_are_redacted():
    out = job_errors.redact("Authorization: Bearer abc123def456")
    assert "abc123def456" not in out


def test_email_addresses_are_redacted():
    out = job_errors.redact("failed for user someone@example.com")
    assert "someone@example.com" not in out


def test_redaction_bounds_size():
    out = job_errors.redact("x" * 10_000, limit=100)
    assert len(out) < 200 and "more chars" in out


def test_redact_handles_empty_input():
    assert job_errors.redact(None) is None
    assert job_errors.redact("") is None
