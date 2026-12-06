from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

import models  # noqa: F401  (registers every table on Base.metadata)
from config import DATABASE_URL
from database import Base

config = context.config

# Only configure logging when run from the CLI with alembic.ini. When the app
# runs migrations in-process (database.init_db) we must not reset its loggers.
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _url() -> str:
    # A caller may override the URL (tests do); otherwise use the app's config.
    return config.get_main_option("sqlalchemy.url") or DATABASE_URL


def _include_name(name, type_, parent_names):
    """chunks_fts and its shadow tables (Part 12) are FTS5 objects created with
    raw SQL in the migration; they have no model, so autogenerate must skip them."""
    return not (type_ == "table" and name and name.startswith("chunks_fts"))


def _configure(**kwargs):
    context.configure(
        target_metadata=target_metadata,
        include_name=_include_name,
        render_as_batch=True,  # SQLite cannot ALTER most things; batch mode rebuilds tables.
        compare_type=True,
        **kwargs,
    )


def run_migrations_offline() -> None:
    _configure(url=_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        # In-process caller handed us a connection (database.init_db, tests).
        _configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        _configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
