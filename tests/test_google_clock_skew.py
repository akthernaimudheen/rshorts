"""Google sign-in must survive a host clock that is a few seconds off.

FIRST-PARTY TEST.

This is a regression test for a real production failure. The first genuine
Google sign-in returned "Google sign-in could not be verified" with nothing in
the journal but a 400. The cause was that google-auth defaults to
clock_skew_in_seconds=0, and this host — a WSL2 VM that Windows suspends and
resumes — was running four seconds behind Google. Every id_token therefore
carried an `iat` in the host's future and was rejected as used too early.

Four seconds. Nothing about the deployment was wrong except the clock, and the
error message could not say so.
"""

import inspect

import pytest

import google_login


def test_verification_passes_a_clock_skew_allowance():
    """Zero tolerance means any host drift breaks every sign-in."""
    captured = {}

    def fake_verify(encoded, request, audience, **kwargs):
        captured.update(kwargs)
        return {"iss": "https://accounts.google.com", "sub": "s",
                "email": "a@example.com", "email_verified": True,
                "nonce": "n", "azp": audience}

    original = google_login.id_token.verify_oauth2_token
    google_login.id_token.verify_oauth2_token = fake_verify
    try:
        google_login.verify_identity("token", "client-id", "n")
    finally:
        google_login.id_token.verify_oauth2_token = original

    assert captured.get("clock_skew_in_seconds", 0) > 0, (
        "verify_oauth2_token must be given a clock skew allowance; the "
        "library default of 0 rejects tokens on any host whose clock is even "
        "one second behind Google")


def test_the_allowance_is_bounded():
    """Tolerating skew is not the same as not checking freshness. A very large
    window would let a stale token be replayed long after it expired."""
    assert 0 < google_login.CLOCK_SKEW_SECONDS <= 300


def test_a_four_second_lag_would_previously_have_failed():
    """Pins the specific arithmetic that broke production, so nobody
    'simplifies' the allowance back to zero and rediscovers it."""
    host_lag = 4
    assert google_login.CLOCK_SKEW_SECONDS > host_lag


# --------------------------------------------------------------------------- #
# the reason must reach the operator, even though it must not reach the user
# --------------------------------------------------------------------------- #

def test_a_verification_failure_is_logged(caplog):
    """The bare `except Exception` logged nothing, so the journal showed a 400
    and no cause. That is what made a four-second clock error take a debugging
    session rather than a glance."""
    source = inspect.getsource(google_login.callback)
    assert "log.warning" in source, (
        "the verification failure path must log its cause for the operator")


def test_the_logged_reason_is_redacted():
    """A provider error body can carry a token or a secret, and the journal is
    not a place to put one."""
    source = inspect.getsource(google_login.callback)
    assert "redact(" in source


def test_the_callback_never_answers_a_navigating_browser_with_json():
    """The single defect this route had.

    A browser NAVIGATES to the callback - it is not a fetch and there is no
    caller to catch anything. Raising SafeError sent back a JSON body, which
    the browser rendered as a blank page: the app was gone, there was nothing
    to click, and a sign-in that had merely timed out was indistinguishable
    from a dead site. Every exit has to be a redirect.
    """
    source = inspect.getsource(google_login.callback)
    assert "SafeError" not in source, (
        "a raised error here reaches the browser as JSON on a blank page; "
        "redirect with a signin code instead")


def test_the_user_facing_message_stays_vague():
    """Diagnosability for the operator must not become disclosure to an
    anonymous caller.

    The callback redirects rather than raising, because it is a top-level
    navigation and a JSON body renders in the browser as a blank page. What
    reaches the browser is a CODE from a fixed table - a stronger form of the
    same property, because there is no path by which a provider string could be
    interpolated into one.
    """
    source = inspect.getsource(google_login.callback)
    assert '_bounce("unverified")' in source
    assert "could not be verified" in google_login.SIGNIN_CODES["unverified"]
    for line in source.splitlines():
        if "_bounce(" not in line:
            continue
        # Every code the callback can send must be one we wrote down...
        code = line.split('_bounce("', 1)[1].split('"', 1)[0]
        assert code in google_login.SIGNIN_CODES, code
        # ...and the exception detail goes to the log, never to the browser.
        assert "exc" not in line, "exception detail must not reach the user"


# --------------------------------------------------------------------------- #
# the other identity checks must survive the change
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("claims,reason", [
    ({"iss": "https://evil.example", "sub": "s", "email": "a@example.com",
      "email_verified": True, "nonce": "n"}, "issuer"),
    ({"iss": "https://accounts.google.com", "sub": "s",
      "email": "a@example.com", "email_verified": False, "nonce": "n"},
     "unverified email"),
    ({"iss": "https://accounts.google.com", "sub": "s",
      "email": "a@example.com", "email_verified": True, "nonce": "wrong"},
     "nonce"),
    ({"iss": "https://accounts.google.com", "sub": "", "email": "a@e.com",
      "email_verified": True, "nonce": "n"}, "missing subject"),
])
def test_identity_checks_still_reject(claims, reason):
    original = google_login.id_token.verify_oauth2_token
    google_login.id_token.verify_oauth2_token = \
        lambda *a, **k: dict(claims, azp="client-id")
    try:
        with pytest.raises(ValueError):
            google_login.verify_identity("token", "client-id", "n")
    finally:
        google_login.id_token.verify_oauth2_token = original


def test_a_token_minted_for_another_client_is_rejected():
    """azp names the client the token was actually issued to."""
    original = google_login.id_token.verify_oauth2_token
    google_login.id_token.verify_oauth2_token = lambda *a, **k: {
        "iss": "https://accounts.google.com", "sub": "s",
        "email": "a@example.com", "email_verified": True, "nonce": "n",
        "azp": "some-other-client"}
    try:
        with pytest.raises(ValueError):
            google_login.verify_identity("token", "client-id", "n")
    finally:
        google_login.id_token.verify_oauth2_token = original
