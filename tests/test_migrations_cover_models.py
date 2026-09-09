"""Every model must have a migration, and migrations must find the real database.

FIRST-PARTY TEST.

Two failures, one afternoon, from the same root.

A new table was added to `db.py` with a migration written for it, and the
migration was run — `alembic current` reported the new revision as head. It had
in fact migrated a development SQLite file, because `migrations/env.py` never
loaded `.env` and `database_url()` falls back to SQLite when `DATABASE_URL` is
unset. The production database was untouched and said so only when the
application asked for the table: a 500 that reached a creator as "the story
writer is unavailable right now, please try again shortly" - advice that could
never work, about a component that was fine.

So: one test that the schema the migrations build actually matches the models,
and one that the migration environment reads the same configuration the
application does.
"""

import os
import subprocess
import sys

from sqlalchemy import create_engine, inspect

import db as dbmod


def _migrated(tmp_path):
    """A database built the way production is built: by the migrations."""
    url = f"sqlite:///{tmp_path}/schema.db"
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                   env={**os.environ, "DATABASE_URL": url},
                   check=True, capture_output=True)
    return create_engine(url)


def test_every_model_has_a_table_in_the_migrations(tmp_path):
    """A model with no migration works in every test - the SQLite fixtures call
    `create_all` - and fails only in production, on the first request that
    touches it."""
    engine = _migrated(tmp_path)
    built = set(inspect(engine).get_table_names())
    declared = set(dbmod.Base.metadata.tables)
    missing = sorted(declared - built)
    assert not missing, (
        f"declared in db.py but never created by a migration: {missing}")


def test_the_story_drafts_table_is_one_of_them(tmp_path):
    """Named explicitly, because this is the one that got out."""
    engine = _migrated(tmp_path)
    assert "story_drafts" in inspect(engine).get_table_names()


def test_the_migration_environment_reads_the_same_config_as_the_app():
    """`app.py` calls `load_dotenv()`. If the migrations do not, running them
    from a plain shell silently migrates a different database and reports
    success."""
    source = open("migrations/env.py").read()
    assert "load_dotenv" in source
    # Before `import db`, which resolves the URL at import time.
    assert source.index("load_dotenv()") < source.index("\nimport db")


def test_an_explicit_database_url_still_wins(tmp_path):
    """The tests above pass DATABASE_URL in the environment. `load_dotenv` must
    not override it, or every migration test would run against whatever `.env`
    happens to say - including, on a developer machine, production."""
    url = f"sqlite:///{tmp_path}/explicit.db"
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"],
                   env={**os.environ, "DATABASE_URL": url},
                   check=True, capture_output=True)
    assert os.path.exists(f"{tmp_path}/explicit.db")
