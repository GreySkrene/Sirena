"""Explicit, operator-confirmed command for a read-only full library scan."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings, settings
from .database import build_engine, database_requires_migration, upgrade_database
from .durability import DurabilityArtifact, create_catalog_export, create_sqlite_backup
from .models import LibraryRoot, ScanRun
from .reporting import write_scan_report
from .scanner import ScanOptions, scan_library


CONFIRMATION_PHRASE = "SCAN-ALL-SONGS"


class RegisteredRootError(ValueError):
    """The requested catalog root is missing or does not identify one root."""


@dataclass(frozen=True)
class SnapshotPair:
    backup: DurabilityArtifact
    export: DurabilityArtifact


@dataclass(frozen=True)
class FullScanResult:
    scan: ScanRun
    report_path: Path
    before: SnapshotPair
    after: SnapshotPair | None
    after_snapshot_error: str | None


def _arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a confirmed, synchronous, read-only full scan of one registered Sirena library root."
    )
    parser.add_argument(
        "--root",
        required=True,
        help="Existing registered root ID, or an unambiguous registered root label (never a filesystem path).",
    )
    parser.add_argument(
        "--confirm",
        required=True,
        metavar="PHRASE",
        help=f"Must be exactly {CONFIRMATION_PHRASE!r}.",
    )
    parser.add_argument("--database-url", help="Optional SQLite URL; defaults to the project catalog.")
    args = parser.parse_args(argv)
    if args.confirm != CONFIRMATION_PHRASE:
        parser.error(f"--confirm must be exactly {CONFIRMATION_PHRASE!r}")
    return args


def resolve_registered_root(session: Session, identifier: str) -> LibraryRoot:
    """Resolve only an existing root by ID or one unambiguous catalog label."""
    direct = session.get(LibraryRoot, identifier)
    if direct is not None:
        return direct
    normalized = identifier.strip().casefold()
    matches = [
        root
        for root in session.scalars(select(LibraryRoot).order_by(LibraryRoot.display_name, LibraryRoot.id)).all()
        if root.display_name.casefold() == normalized
    ]
    if not matches:
        raise RegisteredRootError(
            "No registered library root matched that ID or label. Register it in Sirena first; do not provide a path."
        )
    if len(matches) > 1:
        raise RegisteredRootError(
            "That registered root label is ambiguous. Re-run with the exact root ID shown in Sirena."
        )
    return matches[0]


def create_snapshot_pair(database_url: str, runtime_settings: Settings) -> SnapshotPair:
    """Create a same-timestamp SQLite backup and portable catalog export."""
    created_at = datetime.now(timezone.utc)
    backup = create_sqlite_backup(
        database_url,
        runtime_settings.resolved_backup_dir,
        runtime_settings.backup_retention_count,
        created_at=created_at,
    )
    engine = build_engine(database_url)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        export = create_catalog_export(
            session,
            runtime_settings.resolved_export_dir,
            runtime_settings.backup_retention_count,
            exported_at=created_at,
        )
    return SnapshotPair(backup=backup, export=export)


def run_full_scan(
    root_identifier: str,
    *,
    database_url: str,
    runtime_settings: Settings = settings,
    output: TextIO = sys.stdout,
) -> FullScanResult:
    """Perform the guarded full scan and create before/after durability pairs.

    This intentionally does not use or alter the HTTP API full-scan guard. It is
    a separate explicit operator command that opens WAV files only for reading.
    """
    if database_requires_migration(database_url):
        create_sqlite_backup(database_url, runtime_settings.resolved_backup_dir, runtime_settings.backup_retention_count)
    upgrade_database(database_url)
    engine = build_engine(database_url)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        root = resolve_registered_root(session, root_identifier)
        root_label, root_id = root.display_name, root.id

    print(f"Starting full read-only scan for registered root {root_label!r} ({root_id}).", file=output)
    print("This is synchronous and may take a while; Sirena does not print per-file progress.", file=output)
    print("Source media is opened only for reading and is never renamed, moved, retagged, or changed.", file=output)
    before = create_snapshot_pair(database_url, runtime_settings)
    print(f"Pre-scan SQLite backup: {before.backup.path}", file=output)
    print(f"Pre-scan JSON export: {before.export.path}", file=output)

    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        root = resolve_registered_root(session, root_id)
        scan = scan_library(session, root, ScanOptions(mode="full"))
        report_path = write_scan_report(scan, runtime_settings.data_dir / "reports")

    after: SnapshotPair | None = None
    after_error: str | None = None
    try:
        # The scanner records a failed ScanRun rather than raising for read or
        # enumeration errors, so this also snapshots a normal failed run.
        after = create_snapshot_pair(database_url, runtime_settings)
    except Exception as error:  # post-scan catalog is still preserved by the pre-scan pair
        after_error = str(error)

    counts = (scan.report or {}).get("counts", {})
    print(f"Full scan {scan.status}: {json.dumps(counts, sort_keys=True)}", file=output)
    print(f"Scan report: {report_path}", file=output)
    if scan.error:
        print(f"Scan error: {scan.error}", file=output)
    if after is not None:
        print(f"Post-scan SQLite backup: {after.backup.path}", file=output)
        print(f"Post-scan JSON export: {after.export.path}", file=output)
    else:
        print(f"WARNING: post-scan backup/export could not be created: {after_error}", file=output)
    return FullScanResult(scan=scan, report_path=report_path, before=before, after=after, after_snapshot_error=after_error)


def main(argv: list[str] | None = None) -> int:
    args = _arguments(argv)
    database_url = args.database_url or settings.resolved_database_url
    try:
        result = run_full_scan(args.root, database_url=database_url)
    except RegisteredRootError as error:
        print(f"Full scan not started: {error}", file=sys.stderr)
        return 2
    except Exception as error:
        print(f"Full scan failed before or during setup: {error}", file=sys.stderr)
        return 1
    return 0 if result.scan.status == "completed" and result.after is not None else 2


if __name__ == "__main__":
    raise SystemExit(main())
