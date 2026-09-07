import os
import subprocess
import sys
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DatabaseError


def test_postgres_sql_creates_job_kind_before_column():
    env = {
        **os.environ,
        'DATABASE_URL': 'postgresql+psycopg://user:password@example.invalid/app',
        'PYTHON_DOTENV_DISABLED': '1',
    }
    result = subprocess.run(
        [sys.executable, '-m', 'alembic', 'upgrade', '4ba8de24e7da', '--sql'],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    sql = result.stdout.lower()
    assert sql.index('create type job_kind') < sql.index('add column kind job_kind')


def test_migration_preserves_history(tmp_path):
    url = f'sqlite:///{tmp_path}/migration.db'
    env = {**os.environ, 'DATABASE_URL': url}
    subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'f204b490128c'], env=env, check=True, capture_output=True)
    engine = create_engine(url)
    with engine.begin() as s:
        s.execute(text("INSERT INTO users (id,email,email_normalised,password_hash,role,status) VALUES ('legacy','owner@example.com','owner@example.com','hash','admin','active')"))
        s.execute(text("INSERT INTO credit_grants (id,user_id,credits,reason) VALUES ('grant','legacy',17,'Existing balance')"))
    subprocess.run([sys.executable, '-m', 'alembic', 'upgrade', 'head'], env=env, check=True, capture_output=True)
    with engine.connect() as s:
        assert s.execute(text('SELECT credits FROM credit_grants')).scalar() == 17
        assert s.execute(text('SELECT status,counted FROM beta_applications')).one() == ('approved', 0)
        assert s.execute(text('SELECT completed,registration_open,generation_enabled FROM beta_control')).one() == (0, 0, 0)
    with pytest.raises(DatabaseError), engine.begin() as s:
        s.execute(text('UPDATE credit_grants SET credits=200'))
    with pytest.raises(DatabaseError), engine.begin() as s:
        s.execute(text('DELETE FROM beta_control'))
