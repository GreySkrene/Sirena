"""Idempotent, non-mutating filesystem catalog scan."""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    Anomaly,
    Asset,
    Generation,
    GenerationType,
    LibraryRoot,
    MetadataEvidence,
    PlaylistAssetMembership,
    ScanRun,
    SourcePlaylist,
    SourcePlaylistObservation,
)
from .wav import parse_wav


TYPE_SEED_RE = re.compile(r"^([0-5])\s+star$", re.IGNORECASE)


@dataclass(frozen=True)
class ScanOptions:
    mode: str = "sample"
    sample_limit: int = 25
    selector_seed: str = "phase-0"

    def __post_init__(self) -> None:
        if self.mode not in {"sample", "full"}:
            raise ValueError("mode must be sample or full")
        if self.mode == "sample" and self.sample_limit < 1:
            raise ValueError("sample_limit must be positive")


def root_path(root: LibraryRoot) -> Path:
    return Path(root.path).resolve(strict=False)


def safe_asset_path(root: LibraryRoot, relative_path: str) -> Path:
    """Resolve an asset only if it remains below its configured root."""
    base = root_path(root)
    candidate = (base / relative_path).resolve(strict=False)
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise ValueError("asset path escapes configured library root") from exc
    return candidate


def _wav_paths(base: Path) -> list[Path]:
    # rglob only reads directory entries. Symlinks are rejected after resolution.
    candidates = [path for path in base.rglob("*") if path.is_file() and path.suffix.casefold() == ".wav"]
    return sorted(candidates, key=lambda path: path.relative_to(base).as_posix().casefold())


def _file_observation(stat_result: os.stat_result) -> dict[str, int]:
    """The small, non-content record used to prove a scan did not mutate media."""
    return {
        "size": stat_result.st_size,
        "mtime_ns": stat_result.st_mtime_ns,
    }


def choose_sample(root_id: str, paths: list[Path], base: Path, limit: int, seed: str) -> list[Path]:
    """Choose a stable, top-level-folder-stratified sample.

    A sample first takes one path from each deterministic folder stratum (until
    the cap is reached), then repeats the same round through those strata.  This
    keeps a small Phase 0 proof representative of source playlists instead of
    letting a large folder consume the entire global hash ranking.
    """
    if limit <= 0:
        return []

    def relative_key(path: Path) -> str:
        return path.relative_to(base).as_posix().casefold()

    def ranked_hash(scope: str) -> str:
        return hashlib.sha256(f"{seed}\0{root_id}\0{scope}".encode()).hexdigest()

    strata: dict[str, list[Path]] = {}
    for path in paths:
        relative = path.relative_to(base)
        folder = relative.parts[0] if len(relative.parts) > 1 else "."
        strata.setdefault(folder, []).append(path)

    # Folder order and within-folder order are deliberately separate hashes:
    # adding a file to one playlist cannot reshuffle the first candidate of
    # another playlist.
    folders = sorted(strata, key=lambda folder: (ranked_hash(f"folder\0{folder.casefold()}"), folder.casefold()))
    for folder, members in strata.items():
        members.sort(key=lambda path: (ranked_hash(f"path\0{relative_key(path)}"), relative_key(path)))

    selected: list[Path] = []
    offset = 0
    while len(selected) < limit:
        added = False
        for folder in folders:
            members = strata[folder]
            if offset >= len(members):
                continue
            selected.append(members[offset])
            added = True
            if len(selected) == limit:
                break
        if not added:
            break
        offset += 1
    return selected


def _playlist_for_path(session: Session, root: LibraryRoot, path: Path, base: Path) -> SourcePlaylist:
    relative = path.relative_to(base)
    folder = relative.parts[0] if len(relative.parts) > 1 else "."
    existing = session.scalar(
        select(SourcePlaylist).where(SourcePlaylist.library_root_id == root.id, SourcePlaylist.local_folder == folder)
    )
    if existing:
        return existing
    seed_match = TYPE_SEED_RE.match(folder)
    playlist = SourcePlaylist(
        library_root_id=root.id,
        original_name=folder if folder != "." else root.display_name,
        local_folder=folder,
        is_type_seed=int(seed_match.group(1)) if seed_match else None,
    )
    session.add(playlist)
    session.flush()
    return playlist


def _generation_for_asset(session: Session, suno_uuid: str | None, title: str) -> Generation:
    # UUID is the only automatic cross-asset generation identity.  Names never merge.
    if suno_uuid:
        generation = session.scalar(select(Generation).where(Generation.suno_uuid == suno_uuid))
        if generation:
            return generation
        generation = Generation(suno_uuid=suno_uuid, title=title)
    else:
        generation = Generation(title=title)
    session.add(generation)
    session.flush()
    return generation


def _upsert_membership(session: Session, playlist: SourcePlaylist, asset: Asset, scan: ScanRun, ordinal: int) -> None:
    membership = session.scalar(
        select(PlaylistAssetMembership).where(
            PlaylistAssetMembership.source_playlist_id == playlist.id,
            PlaylistAssetMembership.asset_id == asset.id,
        )
    )
    if membership:
        membership.last_observed_scan_id = scan.id
        return
    session.add(
        PlaylistAssetMembership(
            source_playlist_id=playlist.id,
            asset_id=asset.id,
            first_observed_scan_id=scan.id,
            last_observed_scan_id=scan.id,
            source_order=ordinal,
        )
    )


def _seed_type(session: Session, playlist: SourcePlaylist, generation: Generation) -> bool:
    if playlist.is_type_seed is None:
        return False
    existing = session.scalar(
        select(GenerationType).where(
            GenerationType.generation_id == generation.id,
            GenerationType.type_value == playlist.is_type_seed,
            GenerationType.source == "source_playlist",
            GenerationType.source_playlist_id == playlist.id,
        )
    )
    if not existing:
        session.add(
            GenerationType(
                generation_id=generation.id,
                type_value=playlist.is_type_seed,
                source="source_playlist",
                source_playlist_id=playlist.id,
                provenance=f"Seeded from immutable source playlist {playlist.original_name}",
            )
        )
        return True
    return False


def _add_evidence(
    session: Session,
    *,
    generation: Generation,
    asset: Asset,
    field_name: str,
    value: str,
    scan: ScanRun,
) -> None:
    """Keep repeated scans idempotent while retaining durable observed evidence."""
    existing = session.scalar(
        select(MetadataEvidence).where(
            MetadataEvidence.asset_id == asset.id,
            MetadataEvidence.field_name == field_name,
            MetadataEvidence.value == value,
            MetadataEvidence.source == "wav_info_icmt",
        )
    )
    if not existing:
        session.add(
            MetadataEvidence(
                generation_id=generation.id,
                asset_id=asset.id,
                field_name=field_name,
                value=value,
                source="wav_info_icmt",
                confidence="observed",
                scan_run_id=scan.id,
            )
        )


def scan_library(session: Session, root: LibraryRoot, options: ScanOptions = ScanOptions()) -> ScanRun:
    """Scan WAV headers only and persist observations; source media is never modified."""
    base = root_path(root)
    scan = ScanRun(library_root_id=root.id, mode=options.mode, selector_seed=options.selector_seed, sample_limit=options.sample_limit if options.mode == "sample" else None)
    session.add(scan)
    session.flush()
    counts: Counter[str] = Counter()
    playlist_counts: Counter[str] = Counter()
    selection_manifest: list[dict[str, object]] = []
    try:
        if not base.is_dir():
            raise FileNotFoundError(f"configured root is unavailable: {base}")
        paths = _wav_paths(base)
        selected = choose_sample(root.id, paths, base, options.sample_limit, options.selector_seed) if options.mode == "sample" else paths
        counts["discovered"] = len(paths)
        counts["selected"] = len(selected)
        counts["omitted"] = len(paths) - len(selected)
        selected_folders = sorted(
            {
                (path.relative_to(base).parts[0] if len(path.relative_to(base).parts) > 1 else ".")
                for path in selected
            },
            key=str.casefold,
        )
        for ordinal, path in enumerate(selected):
            listed_relative = path.relative_to(base).as_posix()
            manifest_entry: dict[str, object] = {"relative_path": listed_relative}
            # Do not follow a link outside the explicitly configured root.
            try:
                relative = path.resolve(strict=False).relative_to(base).as_posix()
            except ValueError:
                manifest_entry["within_configured_root"] = False
                manifest_entry["outcome"] = "path_outside_root"
                selection_manifest.append(manifest_entry)
                session.add(Anomaly(scan_run_id=scan.id, kind="path_outside_root", detail=str(path)))
                counts["anomalies"] += 1
                continue
            manifest_entry["within_configured_root"] = True
            try:
                before = path.stat()
            except OSError as exc:
                manifest_entry["before"] = None
                manifest_entry["after"] = None
                manifest_entry["unchanged"] = False
                manifest_entry["outcome"] = "stat_error"
                manifest_entry["error"] = str(exc)
                selection_manifest.append(manifest_entry)
                session.add(Anomaly(scan_run_id=scan.id, kind="stat_error", detail=f"{relative}: {exc}"))
                counts["anomalies"] += 1
                continue
            manifest_entry["before"] = _file_observation(before)
            try:
                wav = parse_wav(path)
            except (OSError, ValueError) as exc:
                try:
                    after = path.stat()
                except OSError:
                    after = None
                manifest_entry["after"] = _file_observation(after) if after else None
                manifest_entry["unchanged"] = after is not None and _file_observation(before) == _file_observation(after)
                manifest_entry["outcome"] = "wav_parse_error"
                manifest_entry["error"] = str(exc)
                selection_manifest.append(manifest_entry)
                session.add(Anomaly(scan_run_id=scan.id, kind="wav_parse_error", detail=f"{relative}: {exc}"))
                counts["anomalies"] += 1
                continue
            try:
                after = path.stat()
            except OSError as exc:
                manifest_entry["after"] = None
                manifest_entry["unchanged"] = False
                manifest_entry["outcome"] = "stat_error"
                manifest_entry["error"] = str(exc)
                selection_manifest.append(manifest_entry)
                session.add(Anomaly(scan_run_id=scan.id, kind="stat_error", detail=f"{relative}: {exc}"))
                counts["anomalies"] += 1
                continue
            manifest_entry["after"] = _file_observation(after)
            manifest_entry["unchanged"] = _file_observation(before) == _file_observation(after)
            selection_manifest.append(manifest_entry)
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                manifest_entry["outcome"] = "changed_during_scan"
                session.add(Anomaly(scan_run_id=scan.id, kind="changed_during_scan", detail=relative))
                counts["anomalies"] += 1
                counts["mutation_mismatches"] += 1
                continue
            counts["mutation_checks_passed"] += 1
            counts["uuid_bearing"] += int(wav.suno_uuid is not None)
            counts["uuid_less"] += int(wav.suno_uuid is None)
            counts["duration_available"] += int(wav.duration_ms is not None)
            counts["sample_rate_available"] += int(wav.sample_rate is not None)
            counts["channels_available"] += int(wav.channels is not None)

            playlist = _playlist_for_path(session, root, path, base)
            asset = session.scalar(select(Asset).where(Asset.library_root_id == root.id, Asset.relative_path == relative))
            created = asset is None
            if asset is None:
                generation = _generation_for_asset(session, wav.suno_uuid, path.stem)
                asset = Asset(
                    library_root_id=root.id,
                    generation_id=generation.id,
                    relative_path=relative,
                    filename=path.name,
                    file_size=before.st_size,
                    mtime_ns=before.st_mtime_ns,
                    duration_ms=wav.duration_ms,
                    sample_rate=wav.sample_rate,
                    channels=wav.channels,
                    bits_per_sample=wav.bits_per_sample,
                    last_seen_scan_id=scan.id,
                )
                session.add(asset)
                session.flush()
            else:
                generation = asset.generation
                # A path is a durable physical-asset identity.  If a new embedded UUID
                # disagrees with that identity, it may be a replacement file rather than
                # a retag.  Do not attach the new observation to the old generation.
                if wav.suno_uuid and generation.suno_uuid != wav.suno_uuid:
                    manifest_entry["outcome"] = "identity_conflict"
                    asset.available = False
                    session.add(
                        Anomaly(
                            scan_run_id=scan.id,
                            asset_id=asset.id,
                            kind="identity_conflict",
                            detail=(
                                f"{relative}: existing generation UUID "
                                f"{generation.suno_uuid!r} differs from observed UUID {wav.suno_uuid!r}"
                            ),
                        )
                    )
                    counts["anomalies"] += 1
                    counts["identity_conflicts"] += 1
                    # Membership, type seeding, and metadata evidence would otherwise
                    # contaminate the historical generation.  A future reviewed repair
                    # can create/relink a replacement asset explicitly.
                    continue
                # A path remains one physical asset. Do not relink it merely because title changed.
                asset.file_size = before.st_size
                asset.mtime_ns = before.st_mtime_ns
                asset.duration_ms = wav.duration_ms
                asset.sample_rate = wav.sample_rate
                asset.channels = wav.channels
                asset.bits_per_sample = wav.bits_per_sample
                asset.available = True
                asset.last_seen_scan_id = scan.id
            if created:
                counts["assets_created"] += 1
            else:
                counts["assets_updated"] += 1
            _upsert_membership(session, playlist, asset, scan, ordinal)
            if _seed_type(session, playlist, generation):
                counts["type_seeds_created"] += 1
            playlist_counts[playlist.id] += 1
            if wav.suno_uuid:
                _add_evidence(session, generation=generation, asset=asset, field_name="suno_uuid", value=wav.suno_uuid, scan=scan)
            for comment in wav.comments:
                _add_evidence(session, generation=generation, asset=asset, field_name="comment", value=comment, scan=scan)
            manifest_entry["outcome"] = "indexed"
            counts["scanned"] += 1

        for playlist_id, member_count in playlist_counts.items():
            session.add(SourcePlaylistObservation(source_playlist_id=playlist_id, scan_run_id=scan.id, member_count=member_count, details={"mode": options.mode}))
        # A sample is deliberately non-authoritative: unseen records cannot become offline.
        # A completed full run may mark prior root assets unavailable only after enumeration succeeds.
        if options.mode == "full":
            # Session autoflush is disabled for predictable scan performance.  Persist
            # this run's last_seen values before issuing the bulk database update, or a
            # repeated full scan would mark its just-observed assets unavailable.
            session.flush()
            session.query(Asset).filter(Asset.library_root_id == root.id, Asset.last_seen_scan_id != scan.id).update({Asset.available: False}, synchronize_session=False)
        root.last_seen_at = datetime.now(timezone.utc)
        scan.status = "completed"
        scan.finished_at = datetime.now(timezone.utc)
        counts["playlists_observed"] = len(playlist_counts)
        scan.report = {
            "schema_version": 1,
            "scope": options.mode,
            "partial": options.mode == "sample",
            "disclaimer": (
                "Capped read-only sample; do not compare these counts with full-library totals."
                if options.mode == "sample"
                else "Complete enumeration of this configured root."
            ),
            "selector": {
                "seed": options.selector_seed,
                "sample_limit": options.sample_limit if options.mode == "sample" else None,
                "strategy": "top_level_folder_round_robin" if options.mode == "sample" else "normalized_relative_path",
                "sort": (
                    "sha256(seed, root id, folder/path scope, normalized relative path)"
                    if options.mode == "sample"
                    else "normalized relative path (case-insensitive)"
                ),
                "selected_folders": selected_folders,
                "selected_folder_count": len(selected_folders),
            },
            "selection_manifest": selection_manifest,
            "selection_manifest_sha256": hashlib.sha256(
                json.dumps(selection_manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest(),
            "counts": dict(counts),
            "source_media": {
                "open_mode": "read-only",
                "mutation_check": "pre/post size and mtime_ns",
                "mutation_mismatches": counts["mutation_mismatches"],
            },
        }
        session.commit()
    except Exception as exc:
        # Discard partial catalog mutations and recover even when the original
        # exception left the SQLAlchemy transaction in a failed state.
        scan_id = scan.id
        started_at = scan.started_at
        root_id = root.id
        session.rollback()
        scan = ScanRun(
            id=scan_id,
            library_root_id=root_id,
            mode=options.mode,
            status="failed",
            selector_seed=options.selector_seed,
            sample_limit=options.sample_limit if options.mode == "sample" else None,
            started_at=started_at,
            finished_at=datetime.now(timezone.utc),
            error=str(exc),
        )
        session.add(scan)
        session.commit()
    return scan
