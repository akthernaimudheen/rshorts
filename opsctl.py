"""opsctl.py — operator commands.

FIRST-PARTY MODULE. Not derived from the deleted `cloud/` package.

    python -m opsctl worker
    python -m opsctl recover-stale
    python -m opsctl retention --apply
    python -m opsctl delete-user --user-id <uuid> --apply --confirm <email>
    python -m opsctl status

Two rules throughout:

* **Dry run is the default.** Every destructive command shows what it would do
  and changes nothing unless `--apply` is passed. A tool whose safe mode is
  opt-in eventually deletes something it should not.
* **No shell strings.** argparse for input, subprocess argument lists
  everywhere else. Nothing here interpolates a value into a command line.
"""

import argparse
import getpass
import json
import logging
import os
import sys

import entitlements
import jobqueue
import retention
from db import SessionLocal

log = logging.getLogger("opsctl")


def _setup_logging(verbose: bool = False):
    logging.basicConfig(
        level=logging.DEBUG if verbose else os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s")


def _redis():
    url = os.environ.get("REDIS_URL", "").strip()
    if not url:
        return None
    try:
        import redis as redis_lib
        client = redis_lib.Redis.from_url(url)
        client.ping()
        return client
    except Exception:
        log.warning("Redis unavailable; continuing without queue notifications")
        return None


def _emit(payload: dict) -> None:
    print(json.dumps(payload, indent=2, default=str))


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #

def cmd_worker(args) -> int:
    """Run a processing worker in the foreground.

    Foreground on purpose: a supervisor (systemd, a container runtime) should
    own restarts, not a home-grown daemoniser."""
    import worker
    _setup_logging(args.verbose)
    worker.run_forever(redis_client=_redis(), once=args.once)
    return 0


def cmd_recover_stale(args) -> int:
    """Requeue or terminally fail jobs whose worker died."""
    _setup_logging(args.verbose)
    with SessionLocal() as db:
        if not args.apply:
            metrics = jobqueue.queue_metrics(db)
            _emit({"dryRun": True, "wouldReconcile": metrics["staleJobs"],
                   **metrics})
            return 0
        out = jobqueue.reconcile_stale(db, redis_client=_redis())
        # A job that reconciliation gave up on must return its credits.
        released = 0
        from db import Job, JobStatus
        from sqlalchemy import select
        failed = db.execute(
            select(Job).where(Job.status == JobStatus.failed,
                              Job.error_code == "worker_lost")).scalars().all()
        for job in failed:
            if entitlements.release_for_job(db, job_id=job.id):
                released += 1
        db.commit()
        _emit({"dryRun": False, **out, "reservationsReleased": released})
    return 0


def cmd_retention(args) -> int:
    """Delete expired assets' stored bytes."""
    _setup_logging(args.verbose)
    with SessionLocal() as db:
        result = retention.sweep(db, dry_run=not args.apply, limit=args.limit)
        _emit({**result.as_dict(), "retentionHours": retention.retention_hours()})
    return 0


def cmd_delete_user(args) -> int:
    """Remove one user's data. Requires an exact id AND a matching confirmation."""
    _setup_logging(args.verbose)
    with SessionLocal() as db:
        try:
            plan = retention.plan_user_deletion(db, user_id=args.user_id)
        except retention.UnsafeIdentifier as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 2

        if not args.apply:
            _emit({"dryRun": True, "wouldDelete": plan.as_dict()})
            return 0

        # Second factor: the operator must type the account's email. An id
        # alone is easy to paste from the wrong row.
        if args.confirm != plan.email:
            print(f"refused: --confirm must be the account email "
                  f"({plan.email!r} expected)", file=sys.stderr)
            return 2

        done = retention.delete_user_data(db, user_id=args.user_id,
                                          dry_run=False,
                                          actor_user_id=args.actor)
        _emit({"dryRun": False, "deleted": done.as_dict()})
    return 0


def cmd_status(args) -> int:
    """Queue depth, stale count and effective retention policy."""
    _setup_logging(args.verbose)
    with SessionLocal() as db:
        _emit({"queue": jobqueue.queue_metrics(db),
               "acceptingJobs": jobqueue.accepting_jobs(_redis()),
               "retentionHours": retention.retention_hours(),
               "plan": entitlements.BETA_PLAN["code"]})
    return 0


def cmd_bootstrap_admin(args) -> int:
    """Create the first administrator without hard-coded credentials."""
    import accounts

    password = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD")
    if not password:
        password = getpass.getpass("Admin password (12+ characters): ")
    with SessionLocal() as db:
        try:
            user = accounts.bootstrap_admin(
                db, email=args.email, password=password)
            if args.initial_credits:
                entitlements.grant_credits(
                    db, user_id=user.id, credits=args.initial_credits,
                    reason="operator bootstrap", granted_by=user.id,
                    external_ref=f"bootstrap-admin:{user.id}")
            db.commit()
        except Exception as exc:
            db.rollback()
            print(f"refused: {exc}", file=sys.stderr)
            return 2
        _emit({"adminId": user.id, "email": user.email,
               "credits": entitlements.balance(db, user.id)})
    return 0


def cmd_create_invite(args) -> int:
    """Issue a single-use invitation as an existing administrator."""
    import accounts
    from db import User
    from sqlalchemy import select

    with SessionLocal() as db:
        admin = db.execute(select(User).where(
            User.email_normalised == accounts.normalise_email(args.admin_email)
        )).scalar_one_or_none()
        try:
            accounts.ensure_admin(admin)
            invitation, code = accounts.create_invitation(
                db, email=args.email, invited_by=admin.id,
                initial_credits=args.initial_credits)
            db.commit()
        except Exception as exc:
            db.rollback()
            print(f"refused: {exc}", file=sys.stderr)
            return 2
        # Invitation plaintext is intentionally shown only by this call.
        _emit({"invitationId": invitation.id,
               "email": invitation.email_normalised,
               "code": code,
               "initialCredits": invitation.initial_credits,
               "expiresAt": invitation.expires_at})
    return 0


# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="opsctl", description="Operator commands for the beta.")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("worker", help="run a processing worker")
    p.add_argument("--once", action="store_true",
                   help="process at most one job then exit")
    p.set_defaults(func=cmd_worker)

    p = sub.add_parser("recover-stale", help="requeue or fail abandoned jobs")
    p.add_argument("--apply", action="store_true", help="make changes")
    p.set_defaults(func=cmd_recover_stale)

    p = sub.add_parser("retention", help="delete expired assets")
    p.add_argument("--apply", action="store_true", help="make changes")
    p.add_argument("--limit", type=int, default=retention.DEFAULT_BATCH)
    p.set_defaults(func=cmd_retention)

    p = sub.add_parser("delete-user", help="remove one user's data")
    p.add_argument("--user-id", required=True, help="exact user id")
    p.add_argument("--apply", action="store_true", help="make changes")
    p.add_argument("--confirm", default=None,
                   help="the account's email, required with --apply")
    p.add_argument("--actor", default=None, help="admin user id for the audit")
    p.set_defaults(func=cmd_delete_user)

    p = sub.add_parser("status", help="queue and policy snapshot")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("bootstrap-admin",
                       help="create or promote the first administrator")
    p.add_argument("--email", required=True)
    p.add_argument("--initial-credits", type=int, default=100)
    p.set_defaults(func=cmd_bootstrap_admin)

    p = sub.add_parser("create-invite",
                       help="issue a single-use beta invitation")
    p.add_argument("--admin-email", required=True)
    p.add_argument("--email", required=True, help="invited email address")
    p.add_argument("--initial-credits", type=int, default=50)
    p.set_defaults(func=cmd_create_invite)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
