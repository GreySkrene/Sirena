from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.database import build_engine, upgrade_database
from app.durability import (
    CatalogRestoreError,
    _import_catalog_rows,
    _load_catalog_export,
    _prepare_for_atomic_replace,
    create_catalog_export,
    restore_catalog_export,
)
from app.main import create_app
from app.models import (
    AnnotationEvent,
    Asset,
    Collection,
    CollectionAlias,
    CollectionEvent,
    CollectionGenerationMembership,
    CollectionLineage,
    Generation,
    GenerationTypeOverride,
    LibraryRoot,
    PlaylistAssetMembership,
    ScanRun,
    SourcePlaylist,
    SourcePlaylistStyle,
)

from .helpers import write_wav


def _database_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def _backup_schema_columns(path: Path, table: str) -> set[str]:
    with sqlite3.connect(path) as connection:
        return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def test_atomic_replace_preparation_lets_sqlite_remove_wal_sidecars(tmp_path, monkeypatch):
    """Windows can retain a transient stdlib handle after ``Connection.close``."""
    catalog = tmp_path / "catalog.sqlite3"
    engine = build_engine(_database_url(catalog))
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE sentinel (value INTEGER)")
            connection.exec_driver_sql("INSERT INTO sentinel VALUES (1)")
    finally:
        engine.dispose()

    # A WAL-mode database retains the mode even when its last clean
    # connection has removed the sidecars. Recreate empty sidecars to model
    # the exact post-checkpoint Windows cleanup path without keeping another
    # SQLite connection open (which would violate offline restore's contract).
    catalog.with_name(f"{catalog.name}-wal").write_bytes(b"")
    catalog.with_name(f"{catalog.name}-shm").write_bytes(b"")

    original_unlink = Path.unlink

    def fail_if_sidecar_is_unlinked(path: Path, *args, **kwargs):
        if path.name in {f"{catalog.name}-wal", f"{catalog.name}-shm"}:
            raise PermissionError("simulate a Windows SQLite sidecar handle")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_if_sidecar_is_unlinked)

    _prepare_for_atomic_replace(catalog)

    assert not catalog.with_name(f"{catalog.name}-wal").exists()
    assert not catalog.with_name(f"{catalog.name}-shm").exists()


def test_startup_makes_a_pre_migration_backup_before_upgrading_an_existing_catalog(tmp_path):
    catalog = tmp_path / "catalog.sqlite3"
    database_url = _database_url(catalog)
    configuration = Config(str(Path(__file__).resolve().parents[2] / "backend" / "alembic.ini"))
    configuration.attributes["database_url"] = database_url
    command.upgrade(configuration, "0001")

    backup_directory = tmp_path / "backups"
    app = create_app(database_url, backup_directory=backup_directory, export_directory=tmp_path / "exports")
    with TestClient(app):
        pass

    backups = sorted(backup_directory.glob("catalog-*.sqlite3"))
    assert backups
    # Revision 0002 adds this field. Its absence proves the backup happened
    # before the startup migration, rather than being a post-upgrade file copy.
    assert "annotation_revision" not in _backup_schema_columns(backups[0], "generations")
    assert "annotation_revision" in _backup_schema_columns(catalog, "generations")


def test_snapshot_endpoint_creates_restorable_catalog_backup_and_portable_export(tmp_path):
    catalog = tmp_path / "catalog.sqlite3"
    backup_directory = tmp_path / "backups"
    export_directory = tmp_path / "exports"
    media_root = tmp_path / "media"
    media = media_root / "5 Star" / "song.wav"
    write_wav(media, comment="Suno id aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
    original_media = media.read_bytes()
    app = create_app(
        _database_url(catalog),
        backup_directory=backup_directory,
        export_directory=export_directory,
        backup_retention_count=4,
    )

    with TestClient(app) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        scan = client.post(
            "/api/scans",
            json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 1},
        )
        assert scan.status_code == 201
        generation = client.get("/api/generations").json()["items"][0]
        annotation = client.patch(
            f"/api/generations/{generation['id']}",
            json={"expected_revision": 0, "personal_rating": 5, "types": [1, 5]},
        )
        assert annotation.status_code == 200
        collection = client.post(
            "/api/collections",
            json={"name": "Keepers", "aliases": ["Favorites"]},
        )
        assert collection.status_code == 201
        membership = client.post(
            f"/api/collections/{collection.json()['id']}/members",
            json={"expected_revision": 0, "generation_id": generation["id"]},
        )
        assert membership.status_code == 200

        response = client.post("/api/durability/snapshot")
        assert response.status_code == 201
        snapshot = response.json()
        status = client.get("/api/durability").json()

    backup_path = backup_directory / snapshot["backup"]["filename"]
    export_path = export_directory / snapshot["export"]["filename"]
    assert backup_path.is_file()
    assert export_path.is_file()
    assert status["latest_backup"] == backup_path.name
    assert status["latest_export"] == export_path.name
    assert media.read_bytes() == original_media

    with sqlite3.connect(backup_path) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("SELECT personal_rating, annotation_revision FROM generations").fetchone() == (5, 1)
        assert restored.execute("SELECT count(*) FROM playlist_asset_memberships").fetchone() == (1,)
        assert restored.execute("SELECT name, revision FROM collections").fetchone() == ("Keepers", 1)
        assert restored.execute("SELECT count(*) FROM collection_generation_memberships").fetchone() == (1,)

    exported = json.loads(export_path.read_text(encoding="utf-8"))
    assert exported["format"] == "amadeus-catalog-export"
    assert exported["version"] == 5
    assert not any(table.startswith("telegram_") for table in exported["catalog"])
    assert exported["catalog"]["library_roots"][0]["path"] == str(media_root.resolve())
    assert exported["catalog"]["source_playlists"][0]["original_name"] == "5 Star"
    assert exported["catalog"]["generations"][0]["personal_rating"] == 5
    assert exported["catalog"]["generation_type_overrides"]
    assert exported["catalog"]["annotation_events"]
    assert len(exported["catalog"]["collections"]) == 1
    assert exported["catalog"]["collections"][0]["name"] == "Keepers"
    assert exported["catalog"]["collections"][0]["revision"] == 1
    assert exported["catalog"]["collection_aliases"][0]["alias"] == "Favorites"
    assert exported["catalog"]["collection_generation_memberships"][0]["generation_id"] == generation["id"]
    assert exported["catalog"]["collection_events"][0]["action"] == "add_member"


def test_snapshot_retention_only_prunes_its_own_artifacts(tmp_path):
    catalog = tmp_path / "catalog.sqlite3"
    backup_directory = tmp_path / "backups"
    export_directory = tmp_path / "exports"
    app = create_app(
        _database_url(catalog),
        backup_directory=backup_directory,
        export_directory=export_directory,
        backup_retention_count=2,
    )
    with TestClient(app) as client:
        unrelated_backup_file = backup_directory / "do-not-delete.sqlite3"
        unrelated_backup_file.write_text("not managed by Amadeus", encoding="utf-8")
        for _ in range(3):
            assert client.post("/api/durability/snapshot").status_code == 201

    assert unrelated_backup_file.is_file()
    assert len(list(backup_directory.glob("catalog-*.sqlite3"))) == 2
    assert len(list(export_directory.glob("catalog-*.json"))) == 2


def test_offline_restore_round_trips_catalog_relationships_and_keeps_media_unchanged(tmp_path):
    catalog = tmp_path / "catalog.sqlite3"
    backup_directory = tmp_path / "backups"
    export_directory = tmp_path / "exports"
    media_root = tmp_path / "media"
    media = media_root / "5 Star" / "sentinel.wav"
    write_wav(media, comment="Suno id bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    original_media = media.read_bytes()
    database_url = _database_url(catalog)
    engine = build_engine(database_url)
    upgrade_database(database_url)
    generation_id = "generation-1"
    first = "collection-1"
    second = "collection-2"
    try:
        with Session(engine) as session:
            session.add_all(
                [
                    LibraryRoot(id="root-1", display_name="test", path=str(media_root.resolve())),
                    ScanRun(id="scan-1", library_root_id="root-1", mode="sample", status="complete"),
                    SourcePlaylist(id="playlist-1", library_root_id="root-1", original_name="5 Star", local_folder="5 Star"),
                    Generation(id=generation_id, personal_rating=5, annotation_revision=1, notes="keep this history"),
                ]
            )
            session.flush()
            session.add_all(
                [
                    Asset(
                        id="asset-1",
                        library_root_id="root-1",
                        generation_id=generation_id,
                        relative_path="5 Star/sentinel.wav",
                        filename="sentinel.wav",
                        file_size=len(original_media),
                        mtime_ns=1,
                        last_seen_scan_id="scan-1",
                    ),
                    Collection(id=first, name="Keepers", revision=2),
                    Collection(id=second, name="Later"),
                ]
            )
            session.flush()
            session.add_all(
                [
                    PlaylistAssetMembership(
                        id="membership-1",
                        source_playlist_id="playlist-1",
                        asset_id="asset-1",
                        first_observed_scan_id="scan-1",
                        last_observed_scan_id="scan-1",
                    ),
                    GenerationTypeOverride(id="type-1", generation_id=generation_id, type_value=1, included=True),
                    GenerationTypeOverride(id="type-5", generation_id=generation_id, type_value=5, included=True),
                    AnnotationEvent(
                        id="annotation-1", generation_id=generation_id, revision=1, before_state={}, after_state={}, action="edit"
                    ),
                    SourcePlaylistStyle(
                        id="playlist-style-1",
                        source_playlist_id="playlist-1",
                        value="Cinematic",
                        source="manual",
                        provenance="Manually assigned in Sirena to this source playlist.",
                    ),
                    CollectionAlias(id="alias-1", collection_id=first, alias="Favorites"),
                    CollectionGenerationMembership(id="collection-member-1", collection_id=first, generation_id=generation_id, position=0),
                    CollectionLineage(id="lineage-1", collection_id=first, related_collection_id=second, relation="derived_from"),
                    CollectionEvent(
                        id="collection-event-1", collection_id=first, revision=2, action="add_lineage", before_state={}, after_state={}
                    ),
                ]
            )
            session.commit()
            snapshot = create_catalog_export(session, export_directory, retention_count=8)
    finally:
        engine.dispose()

    restore_input = snapshot.path
    connection = sqlite3.connect(catalog)
    try:
        connection.execute("UPDATE generations SET personal_rating = 1, notes = 'changed after export'")
        connection.commit()
    finally:
        connection.close()

    result = restore_catalog_export(
        restore_input,
        _database_url(catalog),
        backup_directory,
        export_directory,
        retention_count=8,
    )

    assert result.backup.path.is_file()
    assert result.export.path.is_file()
    with sqlite3.connect(result.backup.path) as before_restore:
        assert before_restore.execute("SELECT personal_rating, notes FROM generations").fetchone() == (1, "changed after export")
    before_restore_export = json.loads(result.export.path.read_text(encoding="utf-8"))
    assert before_restore_export["catalog"]["generations"][0]["personal_rating"] == 1

    with sqlite3.connect(catalog) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("PRAGMA foreign_key_check").fetchall() == []
        assert restored.execute("SELECT id, personal_rating, notes, annotation_revision FROM generations").fetchone() == (
            generation_id,
            5,
            "keep this history",
            1,
        )
        assert restored.execute("SELECT count(*) FROM generation_type_overrides").fetchone() == (2,)
        assert restored.execute("SELECT count(*) FROM annotation_events").fetchone() == (1,)
        assert restored.execute(
            "SELECT value, source, provenance FROM source_playlist_styles"
        ).fetchone() == ("Cinematic", "manual", "Manually assigned in Sirena to this source playlist.")
        assert restored.execute("SELECT alias FROM collection_aliases").fetchone() == ("Favorites",)
        assert restored.execute("SELECT collection_id, generation_id, position FROM collection_generation_memberships").fetchone() == (
            first,
            generation_id,
            0,
        )
        assert restored.execute("SELECT collection_id, related_collection_id, relation FROM collection_lineage").fetchone() == (
            first,
            second,
            "derived_from",
        )
    assert media.read_bytes() == original_media


def test_invalid_offline_restore_input_leaves_live_catalog_unchanged(tmp_path):
    catalog = tmp_path / "catalog.sqlite3"
    backup_directory = tmp_path / "backups"
    export_directory = tmp_path / "exports"
    app = create_app(_database_url(catalog), backup_directory=backup_directory, export_directory=export_directory)
    with TestClient(app) as client:
        snapshot = client.post("/api/durability/snapshot").json()

    invalid_export = tmp_path / "invalid.json"
    document = json.loads((export_directory / snapshot["export"]["filename"]).read_text(encoding="utf-8"))
    document["version"] = 999
    invalid_export.write_text(json.dumps(document), encoding="utf-8")
    original_catalog = catalog.read_bytes()

    with pytest.raises(CatalogRestoreError, match="unsupported export version"):
        restore_catalog_export(
            invalid_export,
            _database_url(catalog),
            backup_directory,
            export_directory,
            retention_count=4,
        )

    assert catalog.read_bytes() == original_catalog


def test_offline_restore_accepts_v1_export_without_playlist_style_data(tmp_path):
    """A pre-playlist-style export upgrades truthfully with empty defaults."""
    catalog = tmp_path / "catalog.sqlite3"
    backup_directory = tmp_path / "backups"
    export_directory = tmp_path / "exports"
    media_root = tmp_path / "media"
    write_wav(media_root / "Legacy" / "song.wav")
    app = create_app(_database_url(catalog), backup_directory=backup_directory, export_directory=export_directory)
    with TestClient(app) as client:
        root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
        assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
        snapshot = client.post("/api/durability/snapshot").json()

    document = json.loads((export_directory / snapshot["export"]["filename"]).read_text(encoding="utf-8"))
    document["version"] = 1
    del document["catalog"]["source_playlist_styles"]
    for table in list(document["catalog"]):
        if table.startswith("telegram_"):
            document["catalog"].pop(table)
    for playlist in document["catalog"]["source_playlists"]:
        del playlist["style_revision"]
    legacy_export = tmp_path / "legacy-v1.json"
    legacy_export.write_text(json.dumps(document), encoding="utf-8")

    # This is the same validate-and-import path used by offline restore, kept
    # focused so the test does not intentionally compete with a live app's
    # Windows SQLite handle.
    normalized = _load_catalog_export(legacy_export)
    assert normalized["source_playlist_styles"] == []
    assert normalized["source_playlists"][0]["style_revision"] == 0
    restored_catalog = tmp_path / "restored-v1.sqlite3"
    upgrade_database(_database_url(restored_catalog))
    _import_catalog_rows(restored_catalog, normalized)
    with sqlite3.connect(restored_catalog) as restored:
        assert restored.execute("SELECT style_revision FROM source_playlists").fetchone() == (0,)
        assert restored.execute("SELECT count(*) FROM source_playlist_styles").fetchone() == (0,)
