from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from .database import build_engine, database_requires_migration, upgrade_database
from .models import (
    AnnotationEvent,
    Anomaly,
    Asset,
    BackgroundJob,
    Collection,
    CollectionAlias,
    CollectionEvent,
    CollectionGenerationMembership,
    CollectionLineage,
    Generation,
    GenerationLink,
    GenerationType,
    GenerationTypeOverride,
    GenerationUserTag,
    LibraryRoot,
    MetadataEvidence,
    OrganizeBatch,
    OrganizeBatchItem,
    PlaylistAssetMembership,
    ScanRun,
    SourcePlaylist,
    SourcePlaylistStyle,
    SourcePlaylistObservation,
    TelegramChatPairing,
    TelegramAudioUpload,
    TelegramCallbackAction,
    TelegramDailyCard,
    TelegramPairingCode,
    TelegramUpdateReceipt,
    TelegramWorkerState,
)


BACKUP_FILE_PREFIX = "catalog-"
BACKUP_FILE_GLOB = f"{BACKUP_FILE_PREFIX}*.sqlite3"
EXPORT_FILE_GLOB = f"{BACKUP_FILE_PREFIX}*.json"
EXPORT_FORMAT = "amadeus-catalog-export"
EXPORT_VERSION = 5

# Keep this ordered by foreign-key dependency. It is also the complete current
# JSON export contract. Restore deliberately rejects incomplete or
# unfamiliar table shapes instead of guessing how to interpret catalog data.
CATALOG_MODELS: tuple[tuple[str, Any], ...] = (
    ("library_roots", LibraryRoot),
    ("scan_runs", ScanRun),
    ("source_playlists", SourcePlaylist),
    ("source_playlist_styles", SourcePlaylistStyle),
    ("source_playlist_observations", SourcePlaylistObservation),
    ("generations", Generation),
    ("assets", Asset),
    ("playlist_asset_memberships", PlaylistAssetMembership),
    ("metadata_evidence", MetadataEvidence),
    ("generation_links", GenerationLink),
    ("generation_types", GenerationType),
    ("generation_type_overrides", GenerationTypeOverride),
    ("annotation_events", AnnotationEvent),
    ("generation_user_tags", GenerationUserTag),
    ("organize_batches", OrganizeBatch),
    ("organize_batch_items", OrganizeBatchItem),
    ("collections", Collection),
    ("collection_aliases", CollectionAlias),
    ("collection_generation_memberships", CollectionGenerationMembership),
    ("collection_lineage", CollectionLineage),
    ("collection_events", CollectionEvent),
    ("anomalies", Anomaly),
    ("background_jobs", BackgroundJob),
    ("telegram_pairing_codes", TelegramPairingCode),
    ("telegram_chat_pairings", TelegramChatPairing),
    ("telegram_update_receipts", TelegramUpdateReceipt),
    ("telegram_worker_state", TelegramWorkerState),
    ("telegram_daily_cards", TelegramDailyCard),
    ("telegram_callback_actions", TelegramCallbackAction),
    ("telegram_audio_uploads", TelegramAudioUpload),
)
CATALOG_MODEL_BY_TABLE = dict(CATALOG_MODELS)
# Human-readable exports deliberately exclude every Telegram companion table.
# They otherwise leak pairing identities and transient delivery/update state.
# SQLite backups remain the complete local recovery mechanism.
PORTABLE_CATALOG_MODELS = tuple(
    (table, model) for table, model in CATALOG_MODELS if not table.startswith("telegram_")
)
V2_CATALOG_TABLES = tuple(table for table, _model in PORTABLE_CATALOG_MODELS)
V1_CATALOG_TABLES = tuple(table for table in V2_CATALOG_TABLES if table != "source_playlist_styles")
V3_CATALOG_TABLES = V2_CATALOG_TABLES + (
    "telegram_pairing_codes", "telegram_chat_pairings", "telegram_update_receipts",
)
V4_CATALOG_TABLES = V3_CATALOG_TABLES + ("telegram_worker_state",)


@dataclass(frozen=True)
class DurabilityArtifact:
    path: Path
    created_at: datetime

    def response(self) -> dict[str, str]:
        return {"filename": self.path.name, "created_at": self.created_at.isoformat()}


class CatalogRestoreError(RuntimeError):
    """A restore input or catalog target was not safe to use."""


@dataclass(frozen=True)
class CatalogRestoreResult:
    backup: DurabilityArtifact
    export: DurabilityArtifact


def _table_columns(model: Any) -> tuple[str, ...]:
    return tuple(column.name for column in model.__table__.columns)


V1_SOURCE_PLAYLIST_COLUMNS = tuple(column for column in _table_columns(SourcePlaylist) if column != "style_revision")


def _validate_catalog_export(document: Any) -> dict[str, list[dict[str, Any]]]:
    """Validate a portable format and normalize older data into current rows.

    A strict shape prevents a partial or hand-edited document from silently
    dropping user-owned history when a later schema adds a table or a column.
    """
    if not isinstance(document, dict) or set(document) != {"format", "version", "exported_at", "catalog"}:
        raise CatalogRestoreError("export must contain exactly format, version, exported_at, and catalog")
    if document["format"] != EXPORT_FORMAT:
        raise CatalogRestoreError(f"unsupported export format: {document['format']!r}")
    if document["version"] not in {1, 2, 3, 4, EXPORT_VERSION}:
        raise CatalogRestoreError(f"unsupported export version: {document['version']!r}")
    if not isinstance(document["exported_at"], str):
        raise CatalogRestoreError("exported_at must be an ISO-8601 timestamp")
    try:
        datetime.fromisoformat(document["exported_at"])
    except ValueError as error:
        raise CatalogRestoreError("exported_at must be an ISO-8601 timestamp") from error

    catalog = document["catalog"]
    version = document["version"]
    expected_tables = (
        set(table for table, _model in PORTABLE_CATALOG_MODELS) if version == EXPORT_VERSION
        else set(V4_CATALOG_TABLES) if version == 4
        else set(V3_CATALOG_TABLES) if version == 3
        else set(V2_CATALOG_TABLES) if version == 2
        else set(V1_CATALOG_TABLES)
    )
    if not isinstance(catalog, dict) or set(catalog) != expected_tables:
        raise CatalogRestoreError(f"export catalog table set does not match the version-{version} restore contract")

    validated: dict[str, list[dict[str, Any]]] = {}
    for table, model in CATALOG_MODELS:
        if version == EXPORT_VERSION and table.startswith("telegram_"):
            # A portable restore intentionally makes the companion unpaired.
            # It never restores identities, action IDs, receipts, or worker state.
            validated[table] = []
            continue
        if version < 3 and table in {"telegram_pairing_codes", "telegram_chat_pairings", "telegram_update_receipts"}:
            # Older exports truthfully contain no private Telegram state.
            validated[table] = []
            continue
        if version < 4 and table == "telegram_worker_state":
            validated[table] = []
            continue
        if version < 5 and table in {"telegram_daily_cards", "telegram_callback_actions", "telegram_audio_uploads"}:
            # Interactive card controls were introduced in v5. Earlier
            # portable exports cannot truthfully recreate them.
            validated[table] = []
            continue
        if version == 1 and table == "source_playlist_styles":
            # Playlist-level defaults did not exist in v1.  An empty set is
            # the only truthful migration; do not invent inherited styles.
            validated[table] = []
            continue
        rows = catalog[table]
        if not isinstance(rows, list):
            raise CatalogRestoreError(f"export table {table!r} must be an array")
        expected_columns = set(V1_SOURCE_PLAYLIST_COLUMNS if version == 1 and table == "source_playlists" else _table_columns(model))
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or set(row) != expected_columns:
                raise CatalogRestoreError(
                    f"export row {table}[{index}] does not contain the complete version-{version} column set"
                )
        if version == 1 and table == "source_playlists":
            validated[table] = [{**row, "style_revision": 0} for row in rows]
        else:
            validated[table] = rows
    return validated


def _load_catalog_export(export_path: Path) -> dict[str, list[dict[str, Any]]]:
    try:
        with export_path.open("r", encoding="utf-8") as source:
            document = json.load(source)
    except (OSError, json.JSONDecodeError) as error:
        raise CatalogRestoreError(f"could not read a JSON catalog export: {export_path}") from error
    return _validate_catalog_export(document)


def _sqlite_url(path: Path) -> str:
    return f"sqlite:///{path.resolve().as_posix()}"


def _verify_sqlite_catalog(path: Path, *, require_current_schema: bool) -> None:
    """Check data integrity, FK integrity, and (when requested) current schema."""
    try:
        connection = sqlite3.connect(path)
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()
            foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
            if integrity != ("ok",):
                raise CatalogRestoreError(f"SQLite integrity check failed for {path.name}: {integrity!r}")
            if foreign_keys:
                raise CatalogRestoreError(f"SQLite foreign-key check failed for {path.name}: {foreign_keys[0]!r}")
            if require_current_schema:
                actual_tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                    )
                }
                expected_tables = {"alembic_version", *CATALOG_MODEL_BY_TABLE}
                if actual_tables != expected_tables:
                    raise CatalogRestoreError("catalog schema does not match the current Sirena catalog")
                for table, model in CATALOG_MODELS:
                    actual_columns = {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}
                    if actual_columns != set(_table_columns(model)):
                        raise CatalogRestoreError(f"catalog table {table!r} does not match the current Sirena schema")
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise CatalogRestoreError(f"could not validate SQLite catalog {path}: {error}") from error

    if require_current_schema and database_requires_migration(_sqlite_url(path)):
        raise CatalogRestoreError("catalog is not at the current Sirena migration head")


def _sqlite_value(column: Any, value: Any) -> Any:
    """Match SQLAlchemy's SQLite JSON representation for direct bulk inserts."""
    if isinstance(column.type, JSON):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return value


def _import_catalog_rows(path: Path, catalog: dict[str, list[dict[str, Any]]]) -> None:
    try:
        connection = sqlite3.connect(path)
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN")
            connection.execute("PRAGMA defer_foreign_keys=ON")
            for table, model in CATALOG_MODELS:
                columns = _table_columns(model)
                placeholders = ", ".join("?" for _ in columns)
                column_list = ", ".join(f'"{column}"' for column in columns)
                statement = f'INSERT INTO "{table}" ({column_list}) VALUES ({placeholders})'
                values = [
                    tuple(_sqlite_value(model.__table__.columns[column], row[column]) for column in columns)
                    for row in catalog[table]
                ]
                if values:
                    connection.executemany(statement, values)
            connection.commit()
        finally:
            connection.close()
    except (sqlite3.Error, TypeError, ValueError) as error:
        raise CatalogRestoreError(f"export data could not be imported into a clean catalog: {error}") from error


def _prepare_for_atomic_replace(path: Path) -> None:
    """Require exclusive offline access and clear SQLite journaling before replacement."""
    try:
        connection = sqlite3.connect(path, timeout=0)
        try:
            # This is an offline check. A complete truncating checkpoint must
            # precede the journal-mode transition so no committed WAL pages
            # are lost. Let SQLite remove its own sidecars: on Windows the
            # stdlib connection may still have a transient handle after
            # ``close()``, making a direct Path.unlink() spuriously fail.
            connection.execute("BEGIN EXCLUSIVE")
            connection.execute("COMMIT")
            checkpoint = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            # SQLite reports ``(0, -1, -1)`` for a database already using a
            # rollback journal. That is just as safe as an empty WAL: no
            # reader blocked the checkpoint and no WAL pages remain.
            if checkpoint is None or checkpoint[0] != 0 or checkpoint[1] != checkpoint[2]:
                raise CatalogRestoreError(
                    f"could not checkpoint {path.name}; stop Sirena and any SQLite tools first"
                )
            journal_mode = connection.execute("PRAGMA journal_mode=DELETE").fetchone()
            if journal_mode != ("delete",):
                raise CatalogRestoreError(
                    f"could not clear SQLite journaling for {path.name}; stop Sirena and any SQLite tools first"
                )
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise CatalogRestoreError(
            f"could not get exclusive offline access to {path.name}; stop Sirena and any SQLite tools first"
        ) from error
    sidecars = [path.with_name(f"{path.name}{suffix}") for suffix in ("-wal", "-shm", "-journal")]
    remaining = [sidecar.name for sidecar in sidecars if sidecar.exists()]
    if remaining:
        raise CatalogRestoreError(
            f"catalog still has SQLite sidecar files ({', '.join(remaining)}); stop all catalog users before restoring"
        )


def _remove_temporary_catalog(path: Path) -> None:
    for candidate in (path, path.with_name(f"{path.name}-wal"), path.with_name(f"{path.name}-shm"), path.with_name(f"{path.name}-journal")):
        if candidate.exists():
            candidate.unlink()


def restore_catalog_export(
    export_path: Path,
    database_url: str,
    backup_directory: Path,
    export_directory: Path,
    retention_count: int,
) -> CatalogRestoreResult:
    """Offline-only, all-or-nothing restore of a supported JSON catalog export.

    The input is validated and imported into a sibling temporary database before
    the live catalog is opened.  The existing catalog is then snapshotted to
    both durable formats and atomically replaced only when it is safe to do so.
    Media roots are never enumerated or modified by this operation.
    """
    export_path = export_path.resolve()
    catalog = _load_catalog_export(export_path)
    live_path = sqlite_database_path(database_url)
    if not live_path.is_file():
        raise CatalogRestoreError(f"configured catalog does not exist: {live_path}")
    live_path.parent.mkdir(parents=True, exist_ok=True)

    temporary_name: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".catalog-restore-", suffix=".sqlite3", dir=live_path.parent, delete=False
        ) as temporary:
            temporary_name = temporary.name
        temporary_path = Path(temporary_name)
        temporary_url = _sqlite_url(temporary_path)
        upgrade_database(temporary_url)
        _verify_sqlite_catalog(temporary_path, require_current_schema=True)
        _import_catalog_rows(temporary_path, catalog)
        _verify_sqlite_catalog(temporary_path, require_current_schema=True)
        _prepare_for_atomic_replace(temporary_path)

        # Do not create recovery artifacts until the import has passed every
        # format, schema, integrity, and relationship check above.
        _verify_sqlite_catalog(live_path, require_current_schema=True)
        backup = create_sqlite_backup(database_url, backup_directory, retention_count)
        live_engine = build_engine(database_url)
        try:
            with Session(live_engine) as session:
                export = create_catalog_export(session, export_directory, retention_count)
        finally:
            live_engine.dispose()

        _prepare_for_atomic_replace(live_path)
        try:
            os.replace(temporary_path, live_path)
        except OSError as error:
            raise CatalogRestoreError(
                f"could not atomically replace {live_path.name}; stop Sirena and any SQLite tools before restoring"
            ) from error
        temporary_name = None
        _verify_sqlite_catalog(live_path, require_current_schema=True)
        return CatalogRestoreResult(backup=backup, export=export)
    finally:
        if temporary_name:
            _remove_temporary_catalog(Path(temporary_name))


def sqlite_database_path(database_url: str) -> Path:
    """Return a filesystem SQLite database path, rejecting memory/non-SQLite URLs."""
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise ValueError("durability snapshots require a file-backed SQLite catalog")
    return Path(url.database).resolve()


def _artifact_path(directory: Path, suffix: str, created_at: datetime) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = created_at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    candidate = directory / f"{BACKUP_FILE_PREFIX}{timestamp}{suffix}"
    sequence = 1
    while candidate.exists():
        candidate = directory / f"{BACKUP_FILE_PREFIX}{timestamp}-{sequence}{suffix}"
        sequence += 1
    return candidate


def _prune(directory: Path, pattern: str, retention_count: int) -> None:
    """Remove only completed artifacts made by this service, never arbitrary files."""
    if retention_count < 1:
        raise ValueError("retention_count must be at least 1")
    artifacts = sorted(
        (item for item in directory.glob(pattern) if item.is_file()),
        key=lambda item: (item.stat().st_mtime_ns, item.name),
        reverse=True,
    )
    for artifact in artifacts[retention_count:]:
        artifact.unlink()


def create_sqlite_backup(
    database_url: str,
    backup_directory: Path,
    retention_count: int,
    *,
    created_at: datetime | None = None,
) -> DurabilityArtifact:
    """Create an online, consistent SQLite backup without copying database files.

    SQLite's backup API reads a transactional snapshot, including WAL-backed state.
    The temporary destination is verified before atomically becoming a retained backup.
    """
    source_path = sqlite_database_path(database_url)
    if not source_path.is_file():
        raise FileNotFoundError(f"catalog database does not exist: {source_path}")
    created_at = created_at or datetime.now(timezone.utc)
    destination = _artifact_path(backup_directory, ".sqlite3", created_at)
    temp_name: str | None = None
    source: sqlite3.Connection | None = None
    target: sqlite3.Connection | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".catalog-backup-", suffix=".sqlite3", dir=backup_directory, delete=False
        ) as temporary:
            temp_name = temporary.name
        source = sqlite3.connect(source_path)
        target = sqlite3.connect(temp_name)
        source.backup(target)
        integrity = target.execute("PRAGMA integrity_check").fetchone()
        if integrity != ("ok",):
            raise RuntimeError(f"backup integrity check failed: {integrity!r}")
        target.close()
        target = None
        source.close()
        source = None
        Path(temp_name).replace(destination)
        _prune(backup_directory, BACKUP_FILE_GLOB, retention_count)
        return DurabilityArtifact(path=destination, created_at=created_at)
    finally:
        if target is not None:
            target.close()
        if source is not None:
            source.close()
        if temp_name:
            temporary_path = Path(temp_name)
            if temporary_path.exists():
                temporary_path.unlink()


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"cannot serialize {type(value).__name__}")


def _rows(session: Session, model: Any) -> list[dict[str, Any]]:
    columns = model.__table__.columns
    primary_keys = list(model.__table__.primary_key.columns)
    records = session.scalars(select(model).order_by(*primary_keys)).all()
    return [{column.name: getattr(record, column.name) for column in columns} for record in records]


def build_catalog_export(session: Session, *, exported_at: datetime | None = None) -> dict[str, Any]:
    """Build a portable snapshot of catalog data and imported-source provenance."""
    exported_at = exported_at or datetime.now(timezone.utc)
    return {
        "format": EXPORT_FORMAT,
        "version": EXPORT_VERSION,
        "exported_at": exported_at,
        "catalog": {table: _rows(session, model) for table, model in PORTABLE_CATALOG_MODELS},
    }


def create_catalog_export(
    session: Session,
    export_directory: Path,
    retention_count: int,
    *,
    exported_at: datetime | None = None,
) -> DurabilityArtifact:
    """Write one human-readable JSON export from a single database read snapshot."""
    exported_at = exported_at or datetime.now(timezone.utc)
    destination = _artifact_path(export_directory, ".json", exported_at)
    temp_name: str | None = None
    try:
        # The first SELECT establishes SQLite's WAL snapshot; every subsequent
        # table read occurs in this transaction before the export is written.
        with session.begin():
            document = build_catalog_export(session, exported_at=exported_at)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix=".catalog-export-", suffix=".json", dir=export_directory, delete=False
        ) as temporary:
            temp_name = temporary.name
            json.dump(document, temporary, default=_json_value, ensure_ascii=False, indent=2, sort_keys=True)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        Path(temp_name).replace(destination)
        _prune(export_directory, EXPORT_FILE_GLOB, retention_count)
        return DurabilityArtifact(path=destination, created_at=exported_at)
    finally:
        if temp_name:
            temporary_path = Path(temp_name)
            if temporary_path.exists():
                temporary_path.unlink()
