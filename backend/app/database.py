from __future__ import annotations

import sqlite3
from collections.abc import Generator
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, event
from sqlalchemy.engine import create_engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


def _configure_sqlite(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()


def build_engine(database_url: str | None = None) -> Engine:
    url = database_url or settings.resolved_database_url
    if url.startswith("sqlite:///") and not url.endswith(":memory:"):
        settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, future=True, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    if url.startswith("sqlite"):
        _configure_sqlite(engine)
    return engine


def upgrade_database(database_url: str | None = None) -> None:
    """Apply committed schema migrations to the configured catalog."""
    ini_path = Path(__file__).resolve().parents[1] / "alembic.ini"
    configuration = Config(str(ini_path))
    configuration.attributes["database_url"] = database_url or settings.resolved_database_url
    command.upgrade(configuration, "head")


def database_requires_migration(database_url: str) -> bool:
    """Whether an existing file-backed SQLite catalog needs a schema upgrade.

    It deliberately returns false for absent or empty databases, which do not
    contain user data worth snapshotting before Alembic creates the schema.
    """
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        return False
    catalog_path = Path(url.database).resolve()
    if not catalog_path.is_file():
        return False
    # sqlite3.Connection is a transaction context manager, not a closing
    # context manager. Close explicitly so this inspection cannot retain a
    # Windows file handle across an offline catalog replacement.
    connection = sqlite3.connect(catalog_path)
    try:
        table_names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if not table_names:
            return False
        if "alembic_version" not in table_names:
            return True
        current_revisions = {row[0] for row in connection.execute("SELECT version_num FROM alembic_version")}
    finally:
        connection.close()
    ini_path = Path(__file__).resolve().parents[1] / "alembic.ini"
    expected_revisions = set(ScriptDirectory.from_config(Config(str(ini_path))).get_heads())
    return current_revisions != expected_revisions


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def get_session() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
