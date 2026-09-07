import concurrent.futures
import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
import db
import accounts
import approval_beta as beta
import entitlements
from api_security import SafeError


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv('APPROVAL_BETA_ENABLED', 'true')
    engine = create_engine(f'sqlite:///{tmp_path}/beta.db', connect_args={'timeout': 30})
    db.Base.metadata.create_all(engine)
    maker = sessionmaker(engine, expire_on_commit=False)
    with maker() as s:
        s.add(beta.BetaControl(id=1, registration_open=True, generation_enabled=True))
        for i in range(45):
            s.add(db.User(id=str(i), email=f'{i}@example.com', email_normalised=f'{i}@example.com', password_hash='disabled', status=db.UserStatus.active))
        s.commit()
    return maker


def test_atomic_cap_and_duplicate_application(store):
    def apply(i):
        with store() as s:
            try:
                beta.submit(s, s.get(db.User, str(i)), name='Creator', intended_use='Create test videos')
                s.commit()
                return True
            except SafeError:
                s.rollback()
                return False
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(apply, range(45))) == 40
    with store() as s:
        assert beta.controls(s).completed == 40
        assert not beta.controls(s).registration_open
        row = s.scalar(select(beta.BetaApplication))
        assert beta.submit(s, s.get(db.User, row.user_id), name='Changed', intended_use='Changed purpose').id == row.id
        row.status = 'rejected'
        s.commit()
        assert beta.controls(s).completed == 40


def test_approval_grant_and_worker_hold(store):
    with store() as s:
        user, admin = s.get(db.User, '0'), s.get(db.User, '44')
        beta.submit(s, user, name='Creator', intended_use='Create test videos')
        with pytest.raises(SafeError): beta.require_generation(s, user.id)
        beta.review(s, admin, user.id, 'approved', 'Accepted')
        beta.review(s, admin, user.id, 'suspended', 'Paused access')
        with pytest.raises(SafeError): beta.require_generation(s, user.id)
        beta.review(s, admin, user.id, 'approved', 'Restore access')
        s.commit()
        assert entitlements.balance(s, user.id) == 30
        assert s.scalar(select(func.count(db.CreditGrant.id))) == 1
        job = db.Job(user_id=user.id)
        s.add(job); s.flush()
        with pytest.raises(SafeError): beta.require_generation(s, user.id, job.id)
        entitlements.reserve(s, user_id=user.id, job_id=job.id, credits=30)
        beta.require_generation(s, user.id, job.id)  # held credits fund this job
        beta.controls(s).generation_enabled = False
        s.flush()
        with pytest.raises(SafeError): beta.require_generation(s, user.id, job.id)


def test_flags_disabled(monkeypatch):
    monkeypatch.delenv('APPROVAL_BETA_ENABLED', raising=False)
    assert not beta.enabled()
    beta.require_generation(None, 'missing')
