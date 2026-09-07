"""Exercise actual Alembic upgrades with preexisting wallet data."""
import os
from pathlib import Path
import subprocess
import sys

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import db
import entitlements


def test_upgrade_preserves_old_balances_and_backfills_history(tmp_path):
    url = f"sqlite:///{tmp_path / 'upgrade.sqlite'}"
    env = dict(os.environ, DATABASE_URL=url, PYTHON_DOTENV_DISABLED="1")
    repo = Path(__file__).resolve().parents[1]
    def alembic(*args):
        result = subprocess.run([sys.executable, "-m", "alembic", *args],
                                cwd=repo, env=env, capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
    alembic("upgrade", "4ba8de24e7da")
    engine = create_engine(url)
    maker = sessionmaker(bind=engine)
    with maker() as session:
        user = db.User(email="migration@example.test", email_normalised="migration@example.test",
                       password_hash="test")
        session.add(user)
        session.flush()
        uid = user.id
        session.add(db.CreditGrant(user_id=uid, credits=20, reason="existing"))
        for status in db.ReservationStatus:
            job = db.Job(user_id=uid, status=db.JobStatus.queued)
            session.add(job)
            session.flush()
            session.add(db.CreditReservation(user_id=uid, job_id=job.id, credits=3,
                                             status=status,
                                             settled_at=db.utcnow() if status != db.ReservationStatus.held else None))
            if status == db.ReservationStatus.committed:
                session.add(db.UsageEvent(user_id=uid, job_id=job.id, kind="clip_job", credits=3))
        session.commit()
        before = entitlements.summary(session, uid)
    # This test owns the usage-ledger migration only. Later approval-beta
    # history is deliberately irreversible, so stop at the ledger head here.
    alembic("upgrade", "f204b490128c")
    alembic("upgrade", "f204b490128c")
    with maker() as session:
        assert entitlements.summary(session, uid) == before
        rows = session.scalars(select(db.UsageOperation)).all()
        assert len(rows) == 3
        assert {r.status for r in rows} == {"reserved", "succeeded", "failed"}
        assert sum(r.credits_consumed for r in rows) == 3
        assert sum(r.credits_refunded for r in rows) == 3
        assert all(r.provider_cost_micros is None for r in rows)
        assert len(session.scalars(select(db.UsageOperationEvent)).all()) == 3
    alembic("downgrade", "4ba8de24e7da")
    with maker() as session:
        assert entitlements.summary(session, uid) == before
    engine.dispose()
