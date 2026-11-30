"""Command-line entry point for an explicitly scoped Phase 0 sample scan."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .database import build_engine, database_requires_migration, upgrade_database
from .durability import create_catalog_export, create_sqlite_backup
from .models import LibraryRoot
from .reporting import write_scan_report
from .scanner import ScanOptions, scan_library


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run a capped, read-only WAV sample scan and write its project-local proof report."
    )
    parser.add_argument("--root", required=True, help="Explicit library root to read; source media is never modified.")
    parser.add_argument("--display-name", help="Catalog label for this root (defaults to the final folder name).")
    parser.add_argument("--sample-limit", type=int, default=25, help="Maximum WAV files to inspect (1-500; default: 25).")
    parser.add_argument("--selector-seed", default="phase-0", help="Stable seed used by the folder-stratified selector.")
    parser.add_argument("--database-url", help="Optional SQLite URL; defaults to the project catalog.")
    args = parser.parse_args()
    if not 1 <= args.sample_limit <= 500:
        parser.error("--sample-limit must be between 1 and 500")
    return args


def _registered_root(session: Session, raw_path: str, display_name: str | None) -> LibraryRoot:
    path = str(Path(raw_path).expanduser().resolve(strict=False))
    root = session.scalar(select(LibraryRoot).where(LibraryRoot.path == path))
    if root:
        return root
    root = LibraryRoot(display_name=display_name or Path(path).name or path, path=path)
    session.add(root)
    session.commit()
    return root


def main() -> int:
    args = _arguments()
    database_url = args.database_url or settings.resolved_database_url
    # Migrations, catalog rows, and reports are project-local.  The only source
    # operation delegated to the scanner is opening WAV headers for reading.
    if database_requires_migration(database_url):
        create_sqlite_backup(database_url, settings.resolved_backup_dir, settings.backup_retention_count)
    upgrade_database(database_url)
    engine = build_engine(database_url)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        root = _registered_root(session, args.root, args.display_name)
        scan = scan_library(
            session,
            root,
            ScanOptions(mode="sample", sample_limit=args.sample_limit, selector_seed=args.selector_seed),
        )
        report_path = write_scan_report(scan, settings.data_dir / "reports")
    created_at = datetime.now(timezone.utc)
    create_sqlite_backup(
        database_url,
        settings.resolved_backup_dir,
        settings.backup_retention_count,
        created_at=created_at,
    )
    with Session(engine, autoflush=False, expire_on_commit=False) as export_session:
        create_catalog_export(
            export_session,
            settings.resolved_export_dir,
            settings.backup_retention_count,
            exported_at=created_at,
        )
    print(
        json.dumps(
            {
                "scan_id": scan.id,
                "status": scan.status,
                "report_path": str(report_path),
                "error": scan.error,
            },
            indent=2,
        )
    )
    return 0 if scan.status == "completed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
