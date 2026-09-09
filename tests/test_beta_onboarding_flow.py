"""The whole beta onboarding chain, end to end.

FIRST-PARTY TEST.

    Continue with Google -> application -> pending -> admin approves
    -> 30 credits -> Studio

Every step of that is exercised here against the real handlers, with only the
Google token exchange stubbed — that is the one part that genuinely requires a
human at Google's consent screen. Everything after the redirect comes back is
ordinary code and does not need a real Google account to verify.

This exists because the chain had never been run: production has zero rows in
google_identities, so the first person to try it would have been a real
applicant, and a mistake in the credit grant or the seat counter would have
been discovered by them rather than here.
"""

from urllib.parse import parse_qs, urlsplit

import pytest
from test_api_beta_integration import env, _admin, GOOD_PASSWORD  # noqa: F401

import accounts
import approval_beta as beta
import db
import entitlements


GOOGLE_SUB = "google-oauth2|117"
APPLICANT = "applicant@example.com"


@pytest.fixture()
def beta_env(env, monkeypatch):
    """Approval beta on, Google configured, one seat open."""
    monkeypatch.setenv("APPROVAL_BETA_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_OAUTH_ENABLED", "true")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("GOOGLE_REDIRECT_URI",
                       "http://localhost/api/auth/google/callback")
    admin_id = _admin(env)
    with env["Maker"]() as s:
        s.add(beta.BetaControl(id=1, completed=0, registration_open=True,
                               generation_enabled=True))
        # The owner's own account is not a beta seat and must not consume one.
        s.add(beta.BetaApplication(user_id=admin_id, name="Owner",
                                   intended_use="Existing owner",
                                   counted=False, status="approved"))
        s.commit()
    env["admin_id"] = admin_id
    return env


def _sign_in_with_google(env, monkeypatch, *, sub=GOOGLE_SUB, email=APPLICANT):
    """Drive the real callback with the token exchange stubbed."""
    import google_login
    client = env["client"]
    start = client.get("/api/auth/google/start", follow_redirects=False)
    assert start.status_code == 303
    params = parse_qs(urlsplit(start.headers["location"]).query)

    class TokenResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"id_token": "signed-test-token"}

    monkeypatch.setattr(google_login.httpx, "post",
                        lambda *a, **k: TokenResponse())
    monkeypatch.setattr(
        google_login.id_token, "verify_oauth2_token",
        lambda *a, **k: {"sub": sub, "email": email, "email_verified": True,
                    "iss": "https://accounts.google.com",
                    "nonce": params["nonce"][0]})

    result = client.get(
        f"/api/auth/google/callback?state={params['state'][0]}&code=test",
        follow_redirects=False)
    assert result.status_code == 303, result.text

    # The SPA reads this once after sign-in and echoes it on every mutation;
    # without it the application POST is refused and the seat is never taken.
    csrf = client.get("/api/auth/csrf")
    assert csrf.status_code == 200, csrf.text
    client.headers["X-CSRF-Token"] = csrf.json()["csrfToken"]
    return client


def _admin_client(env):
    from starlette.testclient import TestClient
    c = TestClient(env["app"])
    login = c.post("/api/auth/login", json={"email": "admin@example.com",
                                            "password": GOOD_PASSWORD})
    assert login.status_code == 200, login.text
    c.headers["X-CSRF-Token"] = login.json()["csrfToken"]
    return c


# --------------------------------------------------------------------------- #
# the full chain
# --------------------------------------------------------------------------- #

def test_google_signin_to_studio_with_thirty_credits(beta_env, monkeypatch):
    """The complete path, in one test, in the order a real user walks it."""
    env = beta_env
    user = _sign_in_with_google(env, monkeypatch)

    # 1. Signed in, but not yet a beta member.
    me = user.get("/api/auth/me").json()["user"]
    assert me["betaStatus"] == "application_required"
    user_id = me["id"]

    # 2. No credits before approval. Signing in must not grant anything.
    with env["Maker"]() as s:
        assert entitlements.summary(s, user_id=user_id)["creditsRemaining"] == 0

    # 3. Apply.
    applied = user.post("/api/beta/application",
                        json={"name": "Test Applicant",
                              "intended_use": "Cutting my own travel footage"})
    assert applied.status_code == 200, applied.text
    assert user.get("/api/auth/me").json()["user"]["betaStatus"] == "pending"

    # 4. A pending applicant cannot generate. This is the gate that makes
    #    approval mean something.
    with env["Maker"]() as s:
        asset = db.Asset(user_id=user_id, kind=db.AssetKind.upload,
                         storage_key="pending-source", display_name="v.mp4",
                         content_type="video/mp4", size_bytes=1,
                         completed_at=db.utcnow())
        s.add(asset)
        s.commit()
        upload_id = asset.id
    assert user.post("/api/process",
                     json={"upload_id": upload_id}).status_code == 403

    # 5. The owner approves.
    admin = _admin_client(env)
    review = admin.post(f"/api/admin/beta/applications/{user_id}",
                        json={"status": "approved", "reason": "looks fine"})
    assert review.status_code == 200, review.text

    # 6. Exactly 30 credits. Not 29, not 300.
    with env["Maker"]() as s:
        assert entitlements.summary(s, user_id=user_id)["creditsRemaining"] == 30

    # 7. And the user sees them.
    ents = user.get("/api/entitlements").json()
    assert ents["creditsRemaining"] == 30
    assert user.get("/api/auth/me").json()["user"]["betaStatus"] == "approved"


# --------------------------------------------------------------------------- #
# the ways this could go wrong
# --------------------------------------------------------------------------- #

def test_approving_twice_does_not_grant_sixty(beta_env, monkeypatch):
    """A double-click on Approve, or a re-review after a suspension, must not
    mint credits. The grant carries an external_ref for exactly this."""
    env = beta_env
    user = _sign_in_with_google(env, monkeypatch)
    user_id = user.get("/api/auth/me").json()["user"]["id"]
    user.post("/api/beta/application",
              json={"name": "A", "intended_use": "Cutting my own footage"})

    admin = _admin_client(env)
    for _ in range(3):
        admin.post(f"/api/admin/beta/applications/{user_id}",
                   json={"status": "approved", "reason": "again"})

    with env["Maker"]() as s:
        assert entitlements.summary(s, user_id=user_id)["creditsRemaining"] == 30
        assert s.query(db.CreditGrant).filter_by(user_id=user_id).count() == 1


def test_a_rejected_applicant_gets_nothing(beta_env, monkeypatch):
    env = beta_env
    user = _sign_in_with_google(env, monkeypatch)
    user_id = user.get("/api/auth/me").json()["user"]["id"]
    user.post("/api/beta/application",
              json={"name": "A", "intended_use": "Cutting my own footage"})

    admin = _admin_client(env)
    admin.post(f"/api/admin/beta/applications/{user_id}",
               json={"status": "rejected", "reason": "out of scope"})

    with env["Maker"]() as s:
        assert entitlements.summary(s, user_id=user_id)["creditsRemaining"] == 0
    assert user.get("/api/auth/me").json()["user"]["betaStatus"] == "rejected"


def test_signing_in_again_reuses_the_same_account(beta_env, monkeypatch):
    """Returning users must not get a second account — and therefore must not
    get a second welcome grant or consume a second seat."""
    env = beta_env
    first = _sign_in_with_google(env, monkeypatch)
    user_id = first.get("/api/auth/me").json()["user"]["id"]
    first.post("/api/beta/application",
               json={"name": "A", "intended_use": "Cutting my own footage"})
    approved = _admin_client(env).post(
        f"/api/admin/beta/applications/{user_id}",
        json={"status": "approved", "reason": "approved for beta"})
    assert approved.status_code == 200, approved.text

    again = _sign_in_with_google(env, monkeypatch)
    assert again.get("/api/auth/me").json()["user"]["id"] == user_id

    with env["Maker"]() as s:
        assert s.query(beta.GoogleIdentity).count() == 1
        assert entitlements.summary(s, user_id=user_id)["creditsRemaining"] == 30


def test_google_login_never_takes_over_an_existing_password_account(
        beta_env, monkeypatch):
    """The admin account's address is public. If a Google login matching it by
    email were merged into that account, anyone controlling that mailbox at
    Google would own the operator account."""
    env = beta_env
    import google_login
    client = env["client"]
    start = client.get("/api/auth/google/start", follow_redirects=False)
    params = parse_qs(urlsplit(start.headers["location"]).query)

    class TokenResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"id_token": "t"}

    monkeypatch.setattr(google_login.httpx, "post",
                        lambda *a, **k: TokenResponse())
    monkeypatch.setattr(
        google_login.id_token, "verify_oauth2_token",
        lambda *a, **k: {"sub": "attacker-sub", "email": "admin@example.com",
                    "email_verified": True,
                    "iss": "https://accounts.google.com",
                    "nonce": params["nonce"][0]})

    result = client.get(
        f"/api/auth/google/callback?state={params['state'][0]}&code=x",
        follow_redirects=False)
    # Refused, and the refusal is a redirect the browser can render rather
    # than a JSON body it shows as a blank page. The property that matters is
    # the line below it: no identity was linked to the operator account.
    assert result.status_code == 303
    assert result.headers["location"] == "/?signin=email_exists"
    with env["Maker"]() as s:
        assert s.query(beta.GoogleIdentity).count() == 0


def test_an_unverified_google_email_is_refused(beta_env, monkeypatch):
    """email_verified false means Google has not confirmed the address, so it
    proves nothing about who is signing in."""
    env = beta_env
    import google_login
    client = env["client"]
    start = client.get("/api/auth/google/start", follow_redirects=False)
    params = parse_qs(urlsplit(start.headers["location"]).query)

    class TokenResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"id_token": "t"}

    monkeypatch.setattr(google_login.httpx, "post",
                        lambda *a, **k: TokenResponse())
    monkeypatch.setattr(
        google_login.id_token, "verify_oauth2_token",
        lambda *a, **k: {"sub": "unverified-sub", "email": "nope@example.com",
                    "email_verified": False,
                    "iss": "https://accounts.google.com",
                    "nonce": params["nonce"][0]})

    result = client.get(
        f"/api/auth/google/callback?state={params['state'][0]}&code=x",
        follow_redirects=False)
    # The identity check failed inside verify_identity, so the browser is sent
    # back with the generic "could not be verified" code - never the reason.
    assert result.status_code == 303
    assert result.headers["location"] == "/?signin=unverified"
    with env["Maker"]() as s:
        assert s.query(beta.GoogleIdentity).count() == 0


# --------------------------------------------------------------------------- #
# the 40 seats
# --------------------------------------------------------------------------- #

def test_the_owner_does_not_consume_a_seat(beta_env):
    """counted=False on the owner's application. If the owner took a seat the
    beta would silently be 39 people."""
    env = beta_env
    with env["Maker"]() as s:
        assert s.get(beta.BetaControl, 1).completed == 0


def test_applying_consumes_a_seat(beta_env, monkeypatch):
    env = beta_env
    user = _sign_in_with_google(env, monkeypatch)
    user.post("/api/beta/application",
              json={"name": "A", "intended_use": "Cutting my own footage"})
    with env["Maker"]() as s:
        assert s.get(beta.BetaControl, 1).completed == 1


def test_registration_closes_at_forty(beta_env, monkeypatch):
    """The cap is also a CHECK constraint, so this is belt and braces — but the
    application path should close the door itself rather than relying on the
    database to raise."""
    env = beta_env
    with env["Maker"]() as s:
        control = s.get(beta.BetaControl, 1)
        control.completed = 39
        s.commit()

    user = _sign_in_with_google(env, monkeypatch)
    assert user.post("/api/beta/application",
                     json={"name": "40th",
                           "intended_use": "Cutting my own footage"}
                     ).status_code == 200

    with env["Maker"]() as s:
        control = s.get(beta.BetaControl, 1)
        assert control.completed == 40
        assert control.registration_open is False
