"""accounts.py — users, invitations, sessions, CSRF.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

CHOICES WORTH KNOWING
---------------------
* **Argon2id**, not bcrypt/PBKDF2/sha. Memory-hard, so a leaked table is
  expensive to attack with GPUs.
* **Server-side sessions**, not JWTs. The beta needs instant revocation
  (suspend an account, sign out everywhere); a stateless token cannot do that
  without a denylist that is just a worse session table.
* **Tokens are stored hashed.** The session cookie, invitation code, API token
  and email tokens are all random secrets we hand out once and only ever keep
  a SHA-256 of. A database dump must not be a set of live credentials.
* **Registration is invite-only** and the invitation is bound to the email it
  was issued for, so a leaked code cannot be redeemed by someone else.
* **Enumeration is avoided** on login, registration and password reset: the
  caller cannot tell "no such account" from "wrong password" or "already
  registered".
"""

import hashlib
import hmac
import os
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy import func, select

from db import (AuditEvent, EmailToken, Invitation, Session as SessionRow,
                User, UserRole, UserStatus, as_aware, utcnow)

# Argon2id defaults from argon2-cffi are already sensible; raise memory a
# little because our login rate is low and attacker cost scales with it.
_hasher = PasswordHasher(
    time_cost=int(os.environ.get("ARGON2_TIME_COST", "3")),
    memory_cost=int(os.environ.get("ARGON2_MEMORY_KIB", "65536")),  # 64 MiB
    parallelism=int(os.environ.get("ARGON2_PARALLELISM", "2")),
)

SESSION_COOKIE = "sid"
SESSION_TTL = timedelta(days=int(os.environ.get("SESSION_TTL_DAYS", "14")))
INVITATION_TTL = timedelta(days=int(os.environ.get("INVITATION_TTL_DAYS", "14")))
EMAIL_TOKEN_TTL = timedelta(hours=int(os.environ.get("EMAIL_TOKEN_TTL_HOURS", "24")))

MIN_PASSWORD_LENGTH = int(os.environ.get("MIN_PASSWORD_LENGTH", "12"))


class AuthError(Exception):
    """Deliberately vague at the boundary; detail stays in logs."""


class RegistrationError(Exception):
    pass


# --------------------------------------------------------------------------- #
# primitives
# --------------------------------------------------------------------------- #

def normalise_email(email: str) -> str:
    return (email or "").strip().lower()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    try:
        _hasher.verify(stored_hash, password)
        return True
    except (VerifyMismatchError, InvalidHashError):
        return False
    except Exception:
        # Any other argon2 failure (corrupt hash, bad parameters) is a failed
        # login, never an exception that escapes into a 500.
        return False


def needs_rehash(stored_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(stored_hash)
    except Exception:
        return False


def new_secret(nbytes: int = 32) -> str:
    """URL-safe random secret. Handed to the user once, never stored raw."""
    return secrets.token_urlsafe(nbytes)


def hash_secret(value: str) -> str:
    """SHA-256 for high-entropy secrets we generate ourselves.

    Deliberately NOT Argon2: these are already 256 bits of randomness, so
    stretching buys nothing and would make every request pay for a KDF."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_ip(ip: str | None) -> str | None:
    """Audit rows record a keyed hash, not the address itself."""
    if not ip:
        return None
    key = os.environ.get("IP_HASH_KEY", "dev-ip-hash-key").encode()
    return hmac.new(key, ip.encode("utf-8"), hashlib.sha256).hexdigest()


def validate_password(password: str) -> None:
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        raise RegistrationError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > 1024:
        # Argon2 on an unbounded input is a cheap DoS.
        raise RegistrationError("Password is too long.")


# --------------------------------------------------------------------------- #
# audit
# --------------------------------------------------------------------------- #

def audit(session, *, action: str, actor_user_id=None, subject_user_id=None,
          object_type=None, object_id=None, detail=None, ip=None):
    session.add(AuditEvent(
        action=action, actor_user_id=actor_user_id,
        subject_user_id=subject_user_id, object_type=object_type,
        object_id=object_id, detail=detail, ip_hash=hash_ip(ip)))


# --------------------------------------------------------------------------- #
# invitations
# --------------------------------------------------------------------------- #

def create_invitation(session, *, email: str, invited_by: str | None = None,
                      initial_credits: int = 0, ttl: timedelta | None = None):
    """Returns (Invitation, plaintext_code). The code is shown once."""
    code = new_secret(24)
    invitation = Invitation(
        email_normalised=normalise_email(email),
        code_hash=hash_secret(code),
        invited_by=invited_by,
        initial_credits=max(0, int(initial_credits)),
        expires_at=utcnow() + (ttl or INVITATION_TTL),
    )
    session.add(invitation)
    session.flush()
    audit(session, action="invitation.created", actor_user_id=invited_by,
          object_type="invitation", object_id=invitation.id,
          detail={"email": invitation.email_normalised})
    return invitation, code


def _usable_invitation(session, *, email_normalised: str, code: str):
    invitation = session.execute(
        select(Invitation).where(Invitation.code_hash == hash_secret(code))
    ).scalar_one_or_none()
    if invitation is None:
        return None
    if invitation.redeemed_at or invitation.revoked_at:
        return None
    if as_aware(invitation.expires_at) <= utcnow():
        return None
    # Bound to the invited address: a leaked code is useless to anyone else.
    if invitation.email_normalised != email_normalised:
        return None
    return invitation


def revoke_invitation(session, *, invitation_id: str, actor_user_id=None) -> bool:
    invitation = session.get(Invitation, invitation_id)
    if invitation is None or invitation.redeemed_at or invitation.revoked_at:
        return False
    invitation.revoked_at = utcnow()
    session.flush()
    audit(session, action="invitation.revoked", actor_user_id=actor_user_id,
          object_type="invitation", object_id=invitation_id)
    return True


# --------------------------------------------------------------------------- #
# registration
# --------------------------------------------------------------------------- #

def register(session, *, email: str, password: str, invitation_code: str,
             ip: str | None = None):
    """Invite-only. Returns (User, verification_token_plaintext)."""
    email_normalised = normalise_email(email)
    if not email_normalised or "@" not in email_normalised:
        raise RegistrationError("Enter a valid email address.")
    validate_password(password)

    invitation = _usable_invitation(
        session, email_normalised=email_normalised, code=invitation_code or "")
    if invitation is None:
        # One message for every failure mode: expired, wrong email, already
        # used, nonexistent. Telling them apart is an enumeration oracle.
        raise RegistrationError("That invitation is not valid.")

    existing = session.execute(
        select(User).where(User.email_normalised == email_normalised)
    ).scalar_one_or_none()
    if existing is not None:
        raise RegistrationError("That invitation is not valid.")

    user = User(
        email=email.strip(), email_normalised=email_normalised,
        password_hash=hash_password(password),
        role=UserRole.user, status=UserStatus.pending_verification)
    session.add(user)
    session.flush()

    invitation.redeemed_at = utcnow()
    invitation.redeemed_by = user.id

    if invitation.initial_credits:
        # Imported lazily: entitlements imports db, not accounts.
        import entitlements
        entitlements.grant_credits(
            session, user_id=user.id, credits=invitation.initial_credits,
            reason="beta invitation", granted_by=invitation.invited_by)

    token = issue_email_token(session, user_id=user.id, purpose="verify")
    audit(session, action="user.registered", actor_user_id=user.id,
          subject_user_id=user.id, object_type="user", object_id=user.id, ip=ip)
    session.flush()
    return user, token


# --------------------------------------------------------------------------- #
# email tokens (verification / reset)
# --------------------------------------------------------------------------- #

def issue_email_token(session, *, user_id: str, purpose: str) -> str:
    token = new_secret(32)
    session.add(EmailToken(
        user_id=user_id, purpose=purpose, token_hash=hash_secret(token),
        expires_at=utcnow() + EMAIL_TOKEN_TTL))
    session.flush()
    return token


def _consume_email_token(session, *, token: str, purpose: str):
    from sqlalchemy import update
    claimed = session.execute(update(EmailToken).where(
        EmailToken.token_hash == hash_secret(token), EmailToken.purpose == purpose,
        EmailToken.used_at.is_(None), EmailToken.expires_at > utcnow()
    ).values(used_at=utcnow())).rowcount
    if not claimed:
        return None
    row = session.execute(
        select(EmailToken).where(EmailToken.token_hash == hash_secret(token),
                                 EmailToken.purpose == purpose)
    ).scalar_one_or_none()
    if row is None:
        return None
    row.used_at = utcnow()          # single use
    session.flush()
    return row


def verify_email(session, *, token: str) -> User | None:
    row = _consume_email_token(session, token=token, purpose="verify")
    if row is None:
        return None
    user = session.get(User, row.user_id)
    if user is None:
        return None
    user.email_verified_at = utcnow()
    if user.status is UserStatus.pending_verification:
        user.status = UserStatus.active
    session.flush()
    audit(session, action="user.email_verified", subject_user_id=user.id,
          object_type="user", object_id=user.id)
    return user


def request_password_reset(session, *, email: str) -> str | None:
    """Returns a token when the account exists, else None. The CALLER must
    respond identically either way — the difference is an enumeration oracle."""
    user = session.execute(
        select(User).where(User.email_normalised == normalise_email(email))
    ).scalar_one_or_none()
    if user is None:
        return None
    return issue_email_token(session, user_id=user.id, purpose="reset")


def reset_password(session, *, token: str, new_password: str) -> User | None:
    validate_password(new_password)
    row = _consume_email_token(session, token=token, purpose="reset")
    if row is None:
        return None
    user = session.get(User, row.user_id)
    if user is None:
        return None
    user.password_hash = hash_password(new_password)
    # Changing a password must end every other session: the likeliest reason
    # to reset is that someone else had access.
    revoke_all_sessions(session, user_id=user.id)
    session.flush()
    audit(session, action="user.password_reset", subject_user_id=user.id,
          object_type="user", object_id=user.id)
    return user


# --------------------------------------------------------------------------- #
# login / sessions
# --------------------------------------------------------------------------- #

# Verifying against this when the account does not exist keeps the timing of a
# failed login roughly constant, so response time is not a user oracle.
_DUMMY_HASH = _hasher.hash("timing-equalisation-placeholder")


def authenticate(session, *, email: str, password: str) -> User:
    user = session.execute(
        select(User).where(User.email_normalised == normalise_email(email))
    ).scalar_one_or_none()

    if user is None:
        verify_password(_DUMMY_HASH, password)
        raise AuthError("Invalid email or password.")

    if not verify_password(user.password_hash, password):
        raise AuthError("Invalid email or password.")

    if user.status is UserStatus.suspended:
        raise AuthError("This account is not available.")
    if user.status is UserStatus.pending_verification:
        raise AuthError("Verify your email address to sign in.")

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    user.last_login_at = utcnow()
    session.flush()
    return user


def start_session(session, *, user_id: str, user_agent: str | None = None,
                  ip: str | None = None):
    """Returns (SessionRow, cookie_value, csrf_token). Only the hash is kept."""
    token = new_secret(32)
    csrf_secret = new_secret(16)
    row = SessionRow(
        user_id=user_id, token_hash=hash_secret(token), csrf_secret=csrf_secret,
        expires_at=utcnow() + SESSION_TTL,
        user_agent=(user_agent or "")[:400] or None, ip_hash=hash_ip(ip))
    session.add(row)
    session.flush()
    audit(session, action="session.started", actor_user_id=user_id,
          subject_user_id=user_id, object_type="session", object_id=row.id,
          ip=ip)
    return row, token, csrf_secret


def resolve_session(session, *, cookie_value: str | None):
    """(User, SessionRow) for a live session, else (None, None)."""
    if not cookie_value:
        return None, None
    row = session.execute(
        select(SessionRow).where(SessionRow.token_hash == hash_secret(cookie_value))
    ).scalar_one_or_none()
    if row is None or row.revoked_at or as_aware(row.expires_at) <= utcnow():
        return None, None
    user = session.get(User, row.user_id)
    if user is None or user.status is not UserStatus.active:
        return None, None
    row.last_seen_at = utcnow()
    return user, row


def end_session(session, *, session_id: str) -> bool:
    row = session.get(SessionRow, session_id)
    if row is None or row.revoked_at:
        return False
    row.revoked_at = utcnow()
    session.flush()
    return True


def revoke_all_sessions(session, *, user_id: str) -> int:
    rows = session.execute(
        select(SessionRow).where(SessionRow.user_id == user_id,
                                 SessionRow.revoked_at.is_(None))
    ).scalars().all()
    now = utcnow()
    for row in rows:
        row.revoked_at = now
    session.flush()
    return len(rows)


def purge_expired_sessions(session) -> int:
    rows = session.execute(
        select(SessionRow).where(SessionRow.expires_at <= utcnow())
    ).scalars().all()
    for row in rows:
        session.delete(row)
    session.flush()
    return len(rows)


# --------------------------------------------------------------------------- #
# CSRF (double-submit, bound to the session)
# --------------------------------------------------------------------------- #

def csrf_token_for(session_row: SessionRow) -> str:
    return session_row.csrf_secret


def check_csrf(session_row: SessionRow, supplied: str | None) -> bool:
    if session_row is None or not supplied:
        return False
    return hmac.compare_digest(session_row.csrf_secret, supplied)


# --------------------------------------------------------------------------- #
# roles
# --------------------------------------------------------------------------- #

def is_admin(user: User | None) -> bool:
    return bool(user and user.role is UserRole.admin)


def ensure_admin(user: User | None) -> None:
    if not is_admin(user):
        raise AuthError("Not permitted.")


def bootstrap_admin(session, *, email: str, password: str):
    """First administrator, for a fresh deployment. Idempotent: an existing
    account with this address is promoted rather than duplicated."""
    email_normalised = normalise_email(email)
    user = session.execute(
        select(User).where(User.email_normalised == email_normalised)
    ).scalar_one_or_none()
    if user is None:
        validate_password(password)
        user = User(email=email.strip(), email_normalised=email_normalised,
                    password_hash=hash_password(password))
        session.add(user)
    user.role = UserRole.admin
    user.status = UserStatus.active
    user.email_verified_at = user.email_verified_at or utcnow()
    session.flush()
    audit(session, action="admin.bootstrapped", subject_user_id=user.id,
          object_type="user", object_id=user.id)
    return user


def count_users(session) -> int:
    return int(session.execute(select(func.count(User.id))).scalar_one())
