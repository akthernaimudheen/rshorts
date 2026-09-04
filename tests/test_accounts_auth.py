"""Account, invitation and session behaviour.

FIRST-PARTY TEST. Focus is on the properties that make invite-only access
actually closed, and on not handing an attacker an account-enumeration oracle.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import accounts
import db
import entitlements as ent


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'a.sqlite3'}",
                           future=True,
                           connect_args={"check_same_thread": False})
    db.Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False, future=True)()
    try:
        yield s
    finally:
        s.close()


GOOD_PASSWORD = "correct-horse-battery-staple"


def _invite(session, email="new@example.test", credits=0):
    return accounts.create_invitation(session, email=email,
                                      initial_credits=credits)


# --------------------------------------------------------------------------- #
# passwords
# --------------------------------------------------------------------------- #

def test_password_is_argon2id_and_not_recoverable(session):
    h = accounts.hash_password(GOOD_PASSWORD)
    assert h.startswith("$argon2id$")
    assert GOOD_PASSWORD not in h
    assert accounts.verify_password(h, GOOD_PASSWORD)
    assert not accounts.verify_password(h, "wrong")


def test_corrupt_hash_is_a_failed_login_not_a_crash():
    assert accounts.verify_password("not-a-hash", GOOD_PASSWORD) is False


def test_short_password_rejected():
    with pytest.raises(accounts.RegistrationError):
        accounts.validate_password("short")


def test_absurdly_long_password_rejected():
    """Unbounded input into a memory-hard KDF is a cheap denial of service."""
    with pytest.raises(accounts.RegistrationError):
        accounts.validate_password("x" * 5000)


# --------------------------------------------------------------------------- #
# invite-only registration
# --------------------------------------------------------------------------- #

def test_cannot_register_without_an_invitation(session):
    with pytest.raises(accounts.RegistrationError):
        accounts.register(session, email="nobody@example.test",
                          password=GOOD_PASSWORD, invitation_code="")


def test_cannot_register_with_a_made_up_code(session):
    with pytest.raises(accounts.RegistrationError):
        accounts.register(session, email="nobody@example.test",
                          password=GOOD_PASSWORD, invitation_code="fabricated")


def test_invitation_is_bound_to_the_invited_address(session):
    """A leaked code must be useless to anyone but its recipient."""
    _, code = _invite(session, "invited@example.test")
    with pytest.raises(accounts.RegistrationError):
        accounts.register(session, email="attacker@example.test",
                          password=GOOD_PASSWORD, invitation_code=code)


def test_valid_invitation_creates_a_pending_user(session):
    _, code = _invite(session, "new@example.test")
    user, token = accounts.register(session, email="new@example.test",
                                    password=GOOD_PASSWORD,
                                    invitation_code=code)
    assert user.status is db.UserStatus.pending_verification
    assert user.role is db.UserRole.user
    assert token


def test_invitation_is_single_use(session):
    _, code = _invite(session, "new@example.test")
    accounts.register(session, email="new@example.test",
                      password=GOOD_PASSWORD, invitation_code=code)
    with pytest.raises(accounts.RegistrationError):
        accounts.register(session, email="new@example.test",
                          password=GOOD_PASSWORD, invitation_code=code)


def test_revoked_invitation_cannot_be_redeemed(session):
    inv, code = _invite(session, "new@example.test")
    accounts.revoke_invitation(session, invitation_id=inv.id)
    with pytest.raises(accounts.RegistrationError):
        accounts.register(session, email="new@example.test",
                          password=GOOD_PASSWORD, invitation_code=code)


def test_expired_invitation_cannot_be_redeemed(session):
    from datetime import timedelta
    inv, code = _invite(session, "new@example.test")
    inv.expires_at = db.utcnow() - timedelta(days=1)
    session.flush()
    with pytest.raises(accounts.RegistrationError):
        accounts.register(session, email="new@example.test",
                          password=GOOD_PASSWORD, invitation_code=code)


def test_registration_failures_are_indistinguishable(session):
    """Expired, wrong-email, already-used and nonexistent must all produce the
    same message, or the endpoint becomes an enumeration oracle."""
    inv, code = _invite(session, "new@example.test")
    accounts.register(session, email="new@example.test",
                      password=GOOD_PASSWORD, invitation_code=code)

    messages = set()
    for email, c in [("new@example.test", code),        # already used
                     ("other@example.test", code),      # wrong email
                     ("x@example.test", "made-up")]:    # nonexistent
        try:
            accounts.register(session, email=email, password=GOOD_PASSWORD,
                              invitation_code=c)
        except accounts.RegistrationError as e:
            messages.add(str(e))
    assert len(messages) == 1, f"leaks which check failed: {messages}"


def test_invitation_credits_are_granted_on_redemption(session):
    _, code = _invite(session, "new@example.test", credits=25)
    user, _ = accounts.register(session, email="new@example.test",
                                password=GOOD_PASSWORD, invitation_code=code)
    assert ent.balance(session, user.id) == 25


# --------------------------------------------------------------------------- #
# login
# --------------------------------------------------------------------------- #

def _active_user(session, email="u@example.test"):
    _, code = _invite(session, email)
    user, token = accounts.register(session, email=email,
                                    password=GOOD_PASSWORD,
                                    invitation_code=code)
    accounts.verify_email(session, token=token)
    return user


def test_verified_user_can_log_in(session):
    u = _active_user(session)
    assert accounts.authenticate(session, email="u@example.test",
                                 password=GOOD_PASSWORD).id == u.id


def test_unverified_user_cannot_log_in(session):
    _, code = _invite(session, "p@example.test")
    accounts.register(session, email="p@example.test", password=GOOD_PASSWORD,
                      invitation_code=code)
    with pytest.raises(accounts.AuthError):
        accounts.authenticate(session, email="p@example.test",
                              password=GOOD_PASSWORD)


def test_suspended_user_cannot_log_in(session):
    u = _active_user(session)
    u.status = db.UserStatus.suspended
    session.flush()
    with pytest.raises(accounts.AuthError):
        accounts.authenticate(session, email="u@example.test",
                              password=GOOD_PASSWORD)


def test_unknown_account_and_wrong_password_look_identical(session):
    _active_user(session)
    with pytest.raises(accounts.AuthError) as a:
        accounts.authenticate(session, email="u@example.test", password="nope")
    with pytest.raises(accounts.AuthError) as b:
        accounts.authenticate(session, email="ghost@example.test",
                              password="nope")
    assert str(a.value) == str(b.value)


# --------------------------------------------------------------------------- #
# sessions
# --------------------------------------------------------------------------- #

def test_session_cookie_is_stored_only_as_a_hash(session):
    u = _active_user(session)
    row, cookie, _ = accounts.start_session(session, user_id=u.id)
    assert row.token_hash != cookie
    assert row.token_hash == accounts.hash_secret(cookie)


def test_session_resolves_then_stops_after_logout(session):
    u = _active_user(session)
    row, cookie, _ = accounts.start_session(session, user_id=u.id)
    assert accounts.resolve_session(session, cookie_value=cookie)[0].id == u.id
    accounts.end_session(session, session_id=row.id)
    assert accounts.resolve_session(session, cookie_value=cookie)[0] is None


def test_expired_session_does_not_resolve(session):
    from datetime import timedelta
    u = _active_user(session)
    row, cookie, _ = accounts.start_session(session, user_id=u.id)
    row.expires_at = db.utcnow() - timedelta(seconds=1)
    session.flush()
    assert accounts.resolve_session(session, cookie_value=cookie)[0] is None


def test_suspending_an_account_kills_its_live_sessions(session):
    u = _active_user(session)
    _, cookie, _ = accounts.start_session(session, user_id=u.id)
    u.status = db.UserStatus.suspended
    session.flush()
    assert accounts.resolve_session(session, cookie_value=cookie)[0] is None


def test_password_reset_revokes_every_other_session(session):
    """The likeliest reason to reset is that someone else had access."""
    u = _active_user(session)
    _, cookie, _ = accounts.start_session(session, user_id=u.id)
    token = accounts.request_password_reset(session, email="u@example.test")
    accounts.reset_password(session, token=token,
                            new_password="a-brand-new-password-1")
    assert accounts.resolve_session(session, cookie_value=cookie)[0] is None


def test_reset_request_for_unknown_email_returns_none_not_an_error(session):
    assert accounts.request_password_reset(
        session, email="ghost@example.test") is None


def test_reset_token_is_single_use(session):
    u = _active_user(session)
    token = accounts.request_password_reset(session, email="u@example.test")
    assert accounts.reset_password(session, token=token,
                                   new_password="first-new-password-1")
    assert accounts.reset_password(session, token=token,
                                   new_password="second-new-password-1") is None


def test_verification_token_is_single_use(session):
    _, code = _invite(session, "v@example.test")
    _, token = accounts.register(session, email="v@example.test",
                                 password=GOOD_PASSWORD, invitation_code=code)
    assert accounts.verify_email(session, token=token) is not None
    assert accounts.verify_email(session, token=token) is None


# --------------------------------------------------------------------------- #
# CSRF + roles
# --------------------------------------------------------------------------- #

def test_csrf_token_must_match_the_session(session):
    u = _active_user(session)
    row, _, csrf = accounts.start_session(session, user_id=u.id)
    assert accounts.check_csrf(row, csrf) is True
    assert accounts.check_csrf(row, "wrong") is False
    assert accounts.check_csrf(row, None) is False


def test_csrf_from_another_session_is_rejected(session):
    a = _active_user(session, "a@example.test")
    b = _active_user(session, "b@example.test")
    row_a, _, _ = accounts.start_session(session, user_id=a.id)
    _, _, csrf_b = accounts.start_session(session, user_id=b.id)
    assert accounts.check_csrf(row_a, csrf_b) is False


def test_regular_user_is_not_admin(session):
    assert accounts.is_admin(_active_user(session)) is False


def test_bootstrap_admin_is_idempotent(session):
    a = accounts.bootstrap_admin(session, email="root@example.test",
                                 password=GOOD_PASSWORD)
    b = accounts.bootstrap_admin(session, email="root@example.test",
                                 password=GOOD_PASSWORD)
    assert a.id == b.id
    assert accounts.is_admin(b) is True
    assert accounts.count_users(session) == 1


def test_ensure_admin_raises_for_normal_users(session):
    with pytest.raises(accounts.AuthError):
        accounts.ensure_admin(_active_user(session))


def test_ip_is_hashed_not_stored(session):
    h = accounts.hash_ip("203.0.113.9")
    assert h and "203.0.113.9" not in h and len(h) == 64
