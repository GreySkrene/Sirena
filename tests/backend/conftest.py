from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def app(tmp_path: Path):
    database_url = f"sqlite:///{(tmp_path / 'catalog.sqlite3').as_posix()}"
    return create_app(database_url)


@pytest.fixture
def client(app):
    with TestClient(app) as active:
        yield active


@pytest.fixture
def full_scan_enabled_client(tmp_path: Path):
    """An explicit opt-in client for catalog tests that exercise full scans."""
    database_url = f"sqlite:///{(tmp_path / 'full-scan-catalog.sqlite3').as_posix()}"
    app = create_app(database_url, app_settings=Settings(_env_file=None, allow_full_scan=True))
    with TestClient(app) as active:
        yield active


@pytest.fixture
def media_root(tmp_path: Path) -> Path:
    root = tmp_path / "media"
    root.mkdir()
    return root
