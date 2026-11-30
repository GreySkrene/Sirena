from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.database import build_engine, upgrade_database
from app.full_scan import CONFIRMATION_PHRASE, RegisteredRootError, _arguments, resolve_registered_root, run_full_scan
from app.models import LibraryRoot

from .helpers import write_wav


def _settings(tmp_path: Path):
    return SimpleNamespace(
        data_dir=tmp_path / "data",
        resolved_backup_dir=tmp_path / "data" / "backups",
        resolved_export_dir=tmp_path / "data" / "exports",
        backup_retention_count=10,
    )


def _database_url(tmp_path: Path) -> str:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    return f"sqlite:///{(data_dir / 'catalog.sqlite3').as_posix()}"


def _registered_root(database_url: str, label: str, path: Path) -> LibraryRoot:
    engine = build_engine(database_url)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        root = LibraryRoot(display_name=label, path=str(path.resolve()))
        session.add(root)
        session.commit()
        return root


def test_full_scan_parser_requires_the_explicit_confirmation_phrase():
    with pytest.raises(SystemExit):
        _arguments(["--root", "library", "--confirm", "no"])

    arguments = _arguments(["--root", "library", "--confirm", CONFIRMATION_PHRASE])
    assert arguments.root == "library"


def test_registered_root_resolution_accepts_id_or_one_label_and_rejects_ambiguous(tmp_path):
    database_url = _database_url(tmp_path)
    upgrade_database(database_url)
    first = _registered_root(database_url, "Songs", tmp_path / "media-one")
    _registered_root(database_url, "songs", tmp_path / "media-two")
    engine = build_engine(database_url)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        assert resolve_registered_root(session, first.id).id == first.id
        with pytest.raises(RegisteredRootError, match="ambiguous"):
            resolve_registered_root(session, "SONGS")
        with pytest.raises(RegisteredRootError, match="Register it"):
            resolve_registered_root(session, "C:/not-a-registered-root")


def test_full_scan_command_creates_before_and_after_pairs_and_report_without_media_mutation(tmp_path):
    database_url = _database_url(tmp_path)
    upgrade_database(database_url)
    media = tmp_path / "read-only-media"
    song = media / "Playlist" / "song.wav"
    write_wav(song, comment="Suno id aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    before_stat = song.stat()
    root = _registered_root(database_url, "My registered songs", media)
    output = io.StringIO()

    result = run_full_scan(root.display_name, database_url=database_url, runtime_settings=_settings(tmp_path), output=output)

    assert result.scan.status == "completed"
    assert result.after is not None
    assert result.after_snapshot_error is None
    assert result.before.backup.path.is_file()
    assert result.before.export.path.is_file()
    assert result.after.backup.path.is_file()
    assert result.after.export.path.is_file()
    assert result.report_path == tmp_path / "data" / "reports" / f"full-scan-{result.scan.id}.json"
    assert result.report_path.is_file()
    assert song.stat().st_size == before_stat.st_size
    assert song.stat().st_mtime_ns == before_stat.st_mtime_ns
    text = output.getvalue()
    assert "synchronous" in text
    assert "per-file progress" in text
    assert "Full scan completed" in text


def test_full_scan_command_snapshots_and_reports_a_failed_registered_root(tmp_path):
    database_url = _database_url(tmp_path)
    upgrade_database(database_url)
    root = _registered_root(database_url, "Missing library", tmp_path / "not-present")

    result = run_full_scan(root.id, database_url=database_url, runtime_settings=_settings(tmp_path), output=io.StringIO())

    assert result.scan.status == "failed"
    assert "configured root is unavailable" in (result.scan.error or "")
    assert result.report_path.is_file()
    assert result.after is not None
    assert result.after.backup.path.is_file()
    assert result.after.export.path.is_file()
