from __future__ import annotations

import argparse
from pathlib import Path

from .config import settings
from .durability import CatalogRestoreError, restore_catalog_export


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Offline, all-or-nothing restore of a supported Sirena JSON catalog export."
    )
    parser.add_argument("--export", required=True, type=Path, help="JSON catalog export to restore")
    return parser.parse_args()


def main() -> int:
    arguments = _arguments()
    try:
        result = restore_catalog_export(
            arguments.export,
            settings.resolved_database_url,
            settings.resolved_backup_dir,
            settings.resolved_export_dir,
            settings.backup_retention_count,
        )
    except CatalogRestoreError as error:
        print(f"Sirena restore did not change the catalog: {error}")
        return 1
    print("Sirena catalog restore completed.")
    print(f"Pre-restore SQLite backup: {result.backup.path}")
    print(f"Pre-restore JSON export: {result.export.path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
