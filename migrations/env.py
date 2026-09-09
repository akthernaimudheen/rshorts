"""Alembic environment.

FIRST-PARTY. The connection string is read from DATABASE_URL at runtime and is
never written into alembic.ini, so a password cannot end up in the repository.

Production schema is owned by these migrations. `Base.metadata.create_all` is
used only by the SQLite test fixtures; running it against a real database would
leave Alembic and reality disagreeing about the current revision.
"""

from logging.config import fileConfig

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import engine_from_config, pool

# Before importing db, which resolves DATABASE_URL at import time.
#
# `app.py` loads the same file, so the API and these migrations now read one
# configuration. Without this, `alembic upgrade head` in a plain shell found no
# DATABASE_URL, fell through to the development SQLite default, migrated THAT,
# and reported the new revision as head. The message said success and the real
# database was untouched - which is the worst way for a migration to fail,
# because nothing looks wrong until the application asks for a table.
load_dotenv()

import db  # noqa: E402,F401 - imported so every model registers on Base.metadata
import approval_beta  # noqa: E402,F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = db.Base.metadata
config.set_main_option("sqlalchemy.url", db.database_url())


def run_migrations_offline() -> None:
    context.configure(
        url=db.database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            # Needed so ALTER on SQLite works during local development;
            # harmless on Postgres.
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
