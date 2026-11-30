from __future__ import annotations

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.config import settings
from app.database import Base
from app import models  # noqa: F401 - registers metadata

config = context.config
target_metadata = Base.metadata


def _database_url() -> str:
    """Use exactly the same configured database target as the application."""

    command_line_url = context.get_x_argument(as_dictionary=True).get("database_url")
    application_url = config.attributes.get("database_url")
    return command_line_url or application_url or settings.resolved_database_url


def run_migrations_offline() -> None:
    context.configure(url=_database_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(configuration, prefix="sqlalchemy.", poolclass=pool.NullPool)
    try:
        with connectable.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        # NullPool closes checked-out connections, but disposing the engine is
        # still required to deterministically release Windows SQLite handles.
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
