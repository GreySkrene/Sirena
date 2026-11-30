from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app import database
from app import main as main_module
from app.config import Settings
from app.database import upgrade_database


def _database_url(path) -> str:
    return f"sqlite:///{path.as_posix()}"


def test_database_migration_check_closes_its_sqlite_connection(tmp_path, monkeypatch) -> None:
    catalog = tmp_path / "catalog.sqlite3"
    database_url = _database_url(catalog)
    upgrade_database(database_url)
    original_connect = sqlite3.connect
    connections: list[TrackingConnection] = []

    def tracked_connect(*args, **kwargs):
        connection = TrackingConnection(original_connect(*args, **kwargs))
        connections.append(connection)
        return connection

    monkeypatch.setattr(database.sqlite3, "connect", tracked_connect)

    assert database.database_requires_migration(database_url) is False
    assert len(connections) == 1
    assert connections[0].closed


def test_default_app_database_path_owns_and_disposes_its_engine(tmp_path, monkeypatch) -> None:
    created: list[Engine] = []
    disposed: list[Engine] = []
    original_build_engine = main_module.build_engine
    original_dispose = Engine.dispose

    def track_build_engine(database_url: str):
        engine = original_build_engine(database_url)
        created.append(engine)
        return engine

    def track_dispose(engine: Engine, *args, **kwargs):
        disposed.append(engine)
        return original_dispose(engine, *args, **kwargs)

    monkeypatch.setattr(main_module, "build_engine", track_build_engine)
    monkeypatch.setattr(Engine, "dispose", track_dispose)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    application = main_module.create_app(app_settings=Settings(_env_file=None, data_dir=data_dir))

    with TestClient(application) as client:
        assert client.get("/api/health").status_code == 200

    assert created
    assert created[0] in disposed


class TrackingConnection:
    """Delegate a real sqlite connection while observing explicit closure."""

    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection
        self.closed = False

    def __getattr__(self, name):
        return getattr(self._connection, name)

    def close(self) -> None:
        self.closed = True
        self._connection.close()
