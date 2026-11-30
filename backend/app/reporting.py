"""Durable, reviewable artifacts for read-only catalog scans."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .models import ScanRun


def scan_report_artifact(scan: ScanRun) -> dict[str, Any]:
    """Return a JSON-safe artifact without adding data not observed by the scan."""
    return {
        "artifact_schema_version": 1,
        "scan": {
            "id": scan.id,
            "library_root_id": scan.library_root_id,
            "mode": scan.mode,
            "status": scan.status,
            "selector_seed": scan.selector_seed,
            "sample_limit": scan.sample_limit,
            "started_at": scan.started_at.isoformat() if scan.started_at else None,
            "finished_at": scan.finished_at.isoformat() if scan.finished_at else None,
            "error": scan.error,
        },
        # The embedded scan report contains the selected relative paths and
        # before/after stat observations.  No audio content is copied or hashed.
        "report": scan.report or {},
    }


def write_scan_report(scan: ScanRun, report_dir: Path) -> Path:
    """Atomically write one project-local JSON artifact per completed scan mode."""
    if scan.mode not in {"sample", "full"}:
        raise ValueError(f"unsupported scan report mode: {scan.mode!r}")
    report_dir.mkdir(parents=True, exist_ok=True)
    destination = report_dir / f"{scan.mode}-scan-{scan.id}.json"
    temporary = report_dir / f".{destination.name}.tmp"
    temporary.write_text(
        json.dumps(scan_report_artifact(scan), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, destination)
    return destination
