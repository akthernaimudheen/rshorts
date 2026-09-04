"""Retention and operator commands.

FIRST-PARTY TEST. Requirements 13-17: dry run changes nothing, a sweep removes
real bytes and audits it, non-expired data is preserved, and user deletion
cannot be pointed at an empty, wildcard or nonexistent identifier, nor reach
another account.
"""

from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import db as dbmod
import entitlements
import opsctl
import retention
import storage


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path/'r.sqlite3'}",
                           future=True,
                           connect_args={"check_same_thread": False})
    dbmod.Base.metadata.create_all(engine)
    storage.reset_backend_for_tests(
        storage.LocalFilesystemBackend(root=str(tmp_path / "store")))
    s = sessionmaker(bind=engine, expire_on_commit=False, future=True)()
    try:
        yield s
    finally:
        s.close()
        storage.reset_backend_for_tests(None)


def _user(session, email="r@example.com"):
    u = dbmod.User(email=email, email_normalised=email, password_hash="x",
                   status=dbmod.UserStatus.active)
    session.add(u)
    session.commit()
    return u


def _asset(session, user, *, expired: bool, size=5000, kind=None):
    key = storage.new_storage_key()
    storage.backend().write_stream(key, [b"\x00" * size], "video/mp4")
    when = dbmod.utcnow() + (timedelta(hours=-1) if expired else timedelta(hours=48))
    a = dbmod.Asset(user_id=user.id, kind=kind or dbmod.AssetKind.clip,
                    storage_key=key, display_name="c.mp4",
                    content_type="video/mp4", size_bytes=size,
                    completed_at=dbmod.utcnow(), expires_at=when)
    session.add(a)
    session.commit()
    return a


# --------------------------------------------------------------------------- #
# 13. dry run
# --------------------------------------------------------------------------- #

def test_dry_run_changes_nothing(session):
    user = _user(session)
    asset = _asset(session, user, expired=True)

    result = retention.sweep(session, dry_run=True)
    assert result.dry_run and result.assets_expired == 1

    assert storage.backend().exists(asset.storage_key), "bytes must survive"
    assert session.get(dbmod.Asset, asset.id).deleted_at is None
    assert session.query(dbmod.AuditEvent).count() == 0


# --------------------------------------------------------------------------- #
# 14. real deletion + audit
# --------------------------------------------------------------------------- #

def test_sweep_removes_expired_bytes_and_audits(session):
    user = _user(session)
    asset = _asset(session, user, expired=True, size=8000)
    key = asset.storage_key
    assert storage.backend().exists(key)

    result = retention.sweep(session, dry_run=False)

    assert result.assets_expired == 1
    assert result.bytes_removed == 8000
    assert not storage.backend().exists(key), "stored bytes must actually go"
    assert session.get(dbmod.Asset, asset.id).deleted_at is not None

    events = session.query(dbmod.AuditEvent).filter_by(
        action="retention.sweep").all()
    assert len(events) == 1
    assert events[0].detail["assetsExpired"] == 1


# --------------------------------------------------------------------------- #
# 15. non-expired data is preserved
# --------------------------------------------------------------------------- #

def test_non_expired_assets_are_untouched(session):
    user = _user(session)
    live = _asset(session, user, expired=False)
    dead = _asset(session, user, expired=True)

    retention.sweep(session, dry_run=False)

    assert storage.backend().exists(live.storage_key)
    assert session.get(dbmod.Asset, live.id).deleted_at is None
    assert not storage.backend().exists(dead.storage_key)


def test_one_users_sweep_cannot_reach_another_users_live_data(session):
    """The predicate is purely temporal - there is no user parameter, so no
    caller can aim a sweep at an account."""
    a, b = _user(session, "a@example.com"), _user(session, "b@example.com")
    a_dead = _asset(session, a, expired=True)
    b_live = _asset(session, b, expired=False)

    retention.sweep(session, dry_run=False)

    assert not storage.backend().exists(a_dead.storage_key)
    assert storage.backend().exists(b_live.storage_key)


def test_asset_with_no_expiry_is_never_swept(session):
    user = _user(session)
    key = storage.new_storage_key()
    storage.backend().write_stream(key, [b"\x00" * 100], "video/mp4")
    session.add(dbmod.Asset(user_id=user.id, kind=dbmod.AssetKind.upload,
                            storage_key=key, display_name="x.mp4",
                            content_type="video/mp4", size_bytes=100))
    session.commit()
    retention.sweep(session, dry_run=False)
    assert storage.backend().exists(key)


# --------------------------------------------------------------------------- #
# idempotency + bounds
# --------------------------------------------------------------------------- #

def test_sweep_is_idempotent(session):
    user = _user(session)
    _asset(session, user, expired=True)
    first = retention.sweep(session, dry_run=False)
    second = retention.sweep(session, dry_run=False)
    assert first.assets_expired == 1
    assert second.scanned == 0, "an already-swept asset must not be rescanned"


def test_missing_bytes_are_handled_not_raised(session):
    user = _user(session)
    asset = _asset(session, user, expired=True)
    storage.backend().delete(asset.storage_key)          # vanished underneath us
    result = retention.sweep(session, dry_run=False)
    assert result.errors == 0 and result.already_gone == 1
    assert session.get(dbmod.Asset, asset.id).deleted_at is not None


def test_batch_size_is_bounded(session):
    user = _user(session)
    for _ in range(5):
        _asset(session, user, expired=True)
    result = retention.sweep(session, dry_run=True, limit=2)
    assert result.scanned == 2


def test_retention_policy_has_one_source(session):
    """The API, dashboard and docs must not be able to disagree."""
    assert retention.retention_hours() == \
        entitlements.BETA_PLAN["retention_hours"]
    assert entitlements.summary(session, _user(session).id)["retentionHours"] \
        == retention.retention_hours()


# --------------------------------------------------------------------------- #
# 16. user deletion cannot be aimed carelessly
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("bad", ["", "   ", None, "*", "%", "all", "ALL",
                                 "user-%", "a*b", "?"])
def test_deletion_refuses_empty_or_wildcard_identifiers(session, bad):
    with pytest.raises(retention.UnsafeIdentifier):
        retention.plan_user_deletion(session, user_id=bad)


def test_deletion_refuses_a_nonexistent_identifier(session):
    with pytest.raises(retention.UnsafeIdentifier):
        retention.plan_user_deletion(
            session, user_id="11111111-2222-3333-4444-555555555555")


def test_deletion_dry_run_enumerates_without_deleting(session):
    user = _user(session)
    asset = _asset(session, user, expired=False, size=4242)
    plan = retention.delete_user_data(session, user_id=user.id, dry_run=True)
    assert plan.assets == 1 and plan.bytes_total == 4242
    assert storage.backend().exists(asset.storage_key)


# --------------------------------------------------------------------------- #
# 17. one user's deletion cannot reach another's data
# --------------------------------------------------------------------------- #

def test_deleting_user_a_leaves_user_b_untouched(session):
    a, b = _user(session, "a@example.com"), _user(session, "b@example.com")
    a_asset = _asset(session, a, expired=False)
    b_asset = _asset(session, b, expired=False)

    retention.delete_user_data(session, user_id=a.id, dry_run=False)

    assert not storage.backend().exists(a_asset.storage_key)
    assert storage.backend().exists(b_asset.storage_key), \
        "another account's data must be untouched"
    assert session.get(dbmod.Asset, b_asset.id).deleted_at is None


def test_user_deletion_writes_an_audit_event(session):
    user = _user(session)
    _asset(session, user, expired=False)
    retention.delete_user_data(session, user_id=user.id, dry_run=False)
    events = session.query(dbmod.AuditEvent).filter_by(
        action="user_data.deleted").all()
    assert len(events) == 1 and events[0].subject_user_id == user.id


# --------------------------------------------------------------------------- #
# CLI safety
# --------------------------------------------------------------------------- #

def test_cli_defaults_to_dry_run():
    args = opsctl.build_parser().parse_args(["retention"])
    assert args.apply is False


def test_cli_delete_user_requires_an_id():
    with pytest.raises(SystemExit):
        opsctl.build_parser().parse_args(["delete-user", "--apply"])


def test_cli_delete_user_refuses_without_matching_confirmation(session,
                                                               monkeypatch,
                                                               capsys):
    """An id alone is easy to paste from the wrong row, so --apply also needs
    the account's email."""
    user = _user(session)
    _asset(session, user, expired=False)

    class _Ctx:
        def __enter__(self_inner): return session
        def __exit__(self_inner, *a): return False

    monkeypatch.setattr(opsctl, "SessionLocal", lambda: _Ctx())
    args = opsctl.build_parser().parse_args(
        ["delete-user", "--user-id", user.id, "--apply",
         "--confirm", "wrong@example.com"])
    assert opsctl.cmd_delete_user(args) == 2
    assert "refused" in capsys.readouterr().err


def test_cli_builds_no_shell_strings():
    """Commands are argparse in, argument lists out - nothing interpolates a
    value into a command line."""
    import inspect
    source = inspect.getsource(opsctl)
    assert "shell=True" not in source
    assert "os.system" not in source


def test_cli_bootstraps_admin_without_hardcoded_password(session, monkeypatch,
                                                         capsys):
    class _Ctx:
        def __enter__(self_inner): return session
        def __exit__(self_inner, *a): return False

    monkeypatch.setattr(opsctl, "SessionLocal", lambda: _Ctx())
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD",
                       "correct-horse-battery-staple")
    args = opsctl.build_parser().parse_args([
        "bootstrap-admin", "--email", "owner@example.com",
        "--initial-credits", "75"])
    assert opsctl.cmd_bootstrap_admin(args) == 0
    user = session.query(dbmod.User).filter_by(
        email_normalised="owner@example.com").one()
    assert user.role is dbmod.UserRole.admin
    assert entitlements.balance(session, user.id) == 75
    assert "owner@example.com" in capsys.readouterr().out


def test_cli_admin_can_issue_an_email_bound_invitation(session, monkeypatch,
                                                        capsys):
    import accounts

    admin = accounts.bootstrap_admin(
        session, email="owner@example.com",
        password="correct-horse-battery-staple")
    session.commit()

    class _Ctx:
        def __enter__(self_inner): return session
        def __exit__(self_inner, *a): return False

    monkeypatch.setattr(opsctl, "SessionLocal", lambda: _Ctx())
    args = opsctl.build_parser().parse_args([
        "create-invite", "--admin-email", admin.email,
        "--email", "guest@example.com", "--initial-credits", "25"])
    assert opsctl.cmd_create_invite(args) == 0
    invitation = session.query(dbmod.Invitation).one()
    assert invitation.email_normalised == "guest@example.com"
    assert invitation.initial_credits == 25
    assert '"code"' in capsys.readouterr().out
