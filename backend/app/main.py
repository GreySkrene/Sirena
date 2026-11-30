from __future__ import annotations

import re
import secrets
from urllib.parse import quote, urlsplit
from hashlib import sha256
from contextlib import asynccontextmanager
from datetime import date as calendar_date, datetime, timedelta, timezone
from pathlib import Path
from collections.abc import Iterator
from typing import Any, Callable, Literal
from uuid import NAMESPACE_URL, uuid5

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload, sessionmaker

from .config import PROJECT_DIR, Settings, settings
from .companion import build_companion_router, redact_generation
from .recommendations import CatalogIntent, RecommendationFilters, interpret_catalog_request
from .database import build_engine, database_requires_migration, upgrade_database
from .durability import BACKUP_FILE_GLOB, EXPORT_FILE_GLOB, create_catalog_export, create_sqlite_backup, sqlite_database_path
from .lan_security import (
    SESSION_COOKIE_NAME,
    LanAuthenticator,
    LanSecuritySettings,
    is_valid_pin_hash,
)
from .models import (
    AnnotationEvent, Asset, Generation, GenerationType, GenerationTypeOverride,
    GenerationUserTag, LibraryRoot, OrganizeBatch, OrganizeBatchItem,
    PlaylistAssetMembership, ScanRun, SourcePlaylist, Collection, CollectionAlias,
    CollectionEvent, CollectionGenerationMembership, CollectionLineage,
    SourcePlaylistStyle, TelegramCallbackAction, TelegramChatPairing, TelegramDailyCard,
    TelegramAudioUpload,
)
from .scanner import ScanOptions, safe_asset_path, scan_library
from .telegram_audio import TelegramAudioError, TelegramAudioPreparer, TelegramAudioSource
from .telegram import (
    TelegramConfiguration,
    TelegramDailyScheduler,
    TelegramLongPollWorker,
    TelegramPairingService,
    TelegramTransport,
    TelegramTransportError,
)


# Launcher compatibility contract. Increase only when a new launcher is
# required to safely operate this server; clients may accept newer revisions.
HEALTH_API_REVISION = 2


class RootCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=255)
    path: str = Field(min_length=1)


class ScanRequest(BaseModel):
    library_root_id: str
    mode: Literal["sample", "full"] = "sample"
    sample_limit: int = Field(default=25, ge=1, le=500)
    selector_seed: str = Field(default="phase-0", min_length=1, max_length=255)


class LanLoginRequest(BaseModel):
    """The PIN is accepted only at the login endpoint and is never persisted."""

    pin: str = Field(min_length=1, max_length=128)


class TelegramConfigurationUpdate(BaseModel):
    """Write-only local bot configuration; the token is never returned."""

    model_config = ConfigDict(extra="forbid")
    bot_token: SecretStr = Field(json_schema_extra={"writeOnly": True})


class TelegramDailySendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    local_date: str = Field(alias="date", pattern=r"^\d{4}-\d{2}-\d{2}$")


class GenerationAnnotationPatch(BaseModel):
    """An atomic update to user-owned generation annotations."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    personal_rating: int | None = Field(default=None, ge=1, le=5)
    types: list[int] | None = None
    background_to_stunner: int | None = Field(default=None, ge=1, le=7)
    suno_version: str | None = Field(default=None, max_length=32)
    notes: str | None = Field(default=None, max_length=2000)
    styles: list[str] | None = None
    primary_style: str | None = Field(default=None, max_length=128)
    moods: list[str] | None = None
    issues: list[str] | None = None

    @model_validator(mode="after")
    def validate_edit(self) -> "GenerationAnnotationPatch":
        editable = {"personal_rating", "types", "background_to_stunner", "suno_version", "notes", "styles", "primary_style", "moods", "issues"}
        if not (editable & self.model_fields_set):
            raise ValueError("at least one annotation field must be supplied")
        if "types" in self.model_fields_set:
            if self.types is None:
                raise ValueError("types must be an array")
            if any(type_value < 0 or type_value > 5 for type_value in self.types):
                raise ValueError("type values must be between 0 and 5")
            if len(set(self.types)) != len(self.types):
                raise ValueError("type values must be unique")
        for field_name in ("styles", "moods", "issues"):
            values = getattr(self, field_name)
            if field_name in self.model_fields_set:
                if values is None:
                    raise ValueError(f"{field_name} must be an array")
                _normalize_tag_values(values)
        if "primary_style" in self.model_fields_set and self.primary_style is not None:
            _normalize_tag_value(self.primary_style)
        if "suno_version" in self.model_fields_set and self.suno_version is not None:
            normalized_version = self.suno_version.strip().lower()
            if normalized_version not in {"v3", "v3.5", "v4", "v4.5", "v4.5+", "v5", "v5.5"}:
                raise ValueError("suno_version must be a supported Suno version")
            self.suno_version = normalized_version
        return self


class AnnotationUndoRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)


class SourcePlaylistStylePatch(BaseModel):
    """Replace the local default-style set for one imported source playlist."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    styles: list[str]

    @model_validator(mode="after")
    def validate_styles(self) -> "SourcePlaylistStylePatch":
        self.styles = _normalize_tag_values(self.styles)
        return self


class OrganizeFilters(BaseModel):
    """Only filters represented in the current local catalog are accepted."""

    model_config = ConfigDict(extra="forbid")
    personal_ratings: list[int] | None = None
    types: list[int] | None = None
    background_to_stunner: list[int] | None = None
    tag_kind: Literal["style", "mood", "issue"] | None = None
    tags: list[str] | None = None
    has_notes: bool | None = None

    @model_validator(mode="after")
    def validate_filters(self) -> "OrganizeFilters":
        if self.personal_ratings is not None and (not self.personal_ratings or any(value < 1 or value > 5 for value in self.personal_ratings)):
            raise ValueError("personal_ratings must contain values between 1 and 5")
        if self.types is not None and (not self.types or any(value < 0 or value > 5 for value in self.types)):
            raise ValueError("types must contain values between 0 and 5")
        if self.background_to_stunner is not None and (not self.background_to_stunner or any(value < 1 or value > 7 for value in self.background_to_stunner)):
            raise ValueError("background_to_stunner must contain values between 1 and 7")
        if self.tags is not None:
            self.tags = _normalize_tag_values(self.tags)
            if not self.tags:
                raise ValueError("tags must contain at least one value")
        if self.tags is not None and self.tag_kind is None:
            raise ValueError("tag_kind is required when tags are supplied")
        return self


class OrganizeBatchCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["discovery", "cleanup", "rediscovery", "balanced", "focused"] = "balanced"
    size: int = Field(default=10, ge=5, le=15)
    filters: OrganizeFilters | None = None

    @model_validator(mode="after")
    def focused_requires_a_filter(self) -> "OrganizeBatchCreate":
        meaningful_filters = self.filters is not None and bool(self.filters.model_fields_set - {"tag_kind"})
        if self.mode == "focused" and not meaningful_filters:
            raise ValueError("focused mode requires at least one supported filter")
        return self


class OrganizeBatchItemPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["pending", "completed", "skipped"]


class ExploreBackgroundToStunnerRange(BaseModel):
    """An inclusive range over the stored 1--7 spectrum value."""

    model_config = ConfigDict(extra="forbid")
    min: int = Field(ge=1, le=7)
    max: int = Field(ge=1, le=7)

    @model_validator(mode="after")
    def validate_order(self) -> "ExploreBackgroundToStunnerRange":
        if self.min > self.max:
            raise ValueError("background_to_stunner.min must be less than or equal to max")
        return self


class ExploreFilters(BaseModel):
    """Hard filters backed by catalog fields currently stored locally.

    Version, duration, play history, and AI-derived signals deliberately are not
    accepted: this catalog does not yet store dependable values for them.
    """

    model_config = ConfigDict(extra="forbid")
    styles: list[str] | None = None
    personal_rating_floor: int | None = Field(default=None, ge=1, le=5)
    background_to_stunner: ExploreBackgroundToStunnerRange | None = None
    types: list[int] | None = None
    source_playlist_id: str | None = Field(default=None, min_length=1, max_length=36)
    collection_id: str | None = Field(default=None, min_length=1, max_length=36)

    @model_validator(mode="after")
    def validate_filters(self) -> "ExploreFilters":
        if self.styles is not None:
            self.styles = _normalize_tag_values(self.styles)
            if not self.styles:
                raise ValueError("styles must contain at least one value")
        if self.types is not None:
            if not self.types or any(value < 0 or value > 5 for value in self.types):
                raise ValueError("types must contain values between 0 and 5")
            if len(set(self.types)) != len(self.types):
                raise ValueError("types must be unique")
        return self


class ExploreQueueCreate(BaseModel):
    """A stateless, reproducible Explore request; no queue is persisted."""

    model_config = ConfigDict(extra="forbid")
    seed: str = Field(min_length=1, max_length=255)
    size: int = Field(default=20, ge=1, le=100)
    filters: ExploreFilters | None = None


class CollectionLineageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    related_collection_id: str = Field(min_length=1, max_length=36)
    relation: Literal["derived_from", "merged_into", "replaced_by"]


class CollectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=4000)
    purpose: str | None = Field(default=None, max_length=1000)
    parent_collection_id: str | None = Field(default=None, max_length=36)
    aliases: list[str] = Field(default_factory=list)
    lineage: list[CollectionLineageInput] = Field(default_factory=list)
    generation_ids: list[str] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_initial_members(self) -> "CollectionCreate":
        if len(self.generation_ids) != len(set(self.generation_ids)):
            raise ValueError("generation_ids must be unique")
        if any(not generation_id or len(generation_id) > 36 for generation_id in self.generation_ids):
            raise ValueError("generation_ids must contain valid catalog IDs")
        return self


class CollectionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=4000)
    purpose: str | None = Field(default=None, max_length=1000)
    parent_collection_id: str | None = Field(default=None, max_length=36)
    aliases: list[str] | None = None

    @model_validator(mode="after")
    def validate_edit(self) -> "CollectionPatch":
        if not ({"name", "description", "purpose", "parent_collection_id", "aliases"} & self.model_fields_set):
            raise ValueError("at least one collection field must be supplied")
        return self


class CollectionRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)


class CollectionMemberAdd(CollectionRevisionRequest):
    generation_id: str = Field(min_length=1, max_length=36)
    position: int | None = Field(default=None, ge=0)


class CollectionMemberOrder(CollectionRevisionRequest):
    generation_ids: list[str] = Field(min_length=0)


class CollectionLineageAdd(CollectionRevisionRequest):
    related_collection_id: str = Field(min_length=1, max_length=36)
    relation: Literal["derived_from", "merged_into", "replaced_by"]


RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
STREAM_CHUNK_BYTES = 64 * 1024


def _normalize_tag_value(value: str) -> str:
    normalized = " ".join(value.split())
    if not normalized:
        raise ValueError("tag values cannot be blank")
    if len(normalized) > 128:
        raise ValueError("tag values must be at most 128 characters")
    return normalized


def _normalize_tag_values(values: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        cleaned = _normalize_tag_value(value)
        key = cleaned.casefold()
        if key in seen:
            raise ValueError("tag values must be unique ignoring case")
        seen.add(key)
        normalized.append(cleaned)
    return normalized


def _tag_state(session: Session, generation_id: str) -> dict[str, Any]:
    tags = session.scalars(
        select(GenerationUserTag)
        .where(GenerationUserTag.generation_id == generation_id)
        .order_by(GenerationUserTag.kind, GenerationUserTag.value)
    ).all()
    by_kind = {"style": [], "mood": [], "issue": []}
    primary_style = None
    for tag in tags:
        by_kind[tag.kind].append(tag.value)
        if tag.kind == "style" and tag.is_primary:
            primary_style = tag.value
    return {"styles": by_kind["style"], "primary_style": primary_style, "moods": by_kind["mood"], "issues": by_kind["issue"]}


def _effective_style_values(
    session: Session, generation_ids: list[str],
) -> tuple[dict[str, list[str]], dict[str, list[dict[str, Any]]], dict[str, list[str]]]:
    """Return direct tags, inherited assignment records, and their effective union.

    Playlist styles remain provenance-bearing assignments.  We only combine
    their values for display/filtering; they are never materialized as direct
    ``GenerationUserTag`` rows.
    """
    direct: dict[str, list[str]] = {generation_id: [] for generation_id in generation_ids}
    inherited: dict[str, list[dict[str, Any]]] = {generation_id: [] for generation_id in generation_ids}
    if generation_ids:
        for generation_id, value in session.execute(
            select(GenerationUserTag.generation_id, GenerationUserTag.value)
            .where(GenerationUserTag.generation_id.in_(generation_ids), GenerationUserTag.kind == "style")
            .order_by(GenerationUserTag.value)
        ):
            direct[generation_id].append(value)
        for generation_id, playlist_id, playlist_name, value, source, provenance in session.execute(
            select(
                Asset.generation_id,
                SourcePlaylist.id,
                SourcePlaylist.original_name,
                SourcePlaylistStyle.value,
                SourcePlaylistStyle.source,
                SourcePlaylistStyle.provenance,
            )
            .join(PlaylistAssetMembership, PlaylistAssetMembership.asset_id == Asset.id)
            .join(SourcePlaylist, SourcePlaylist.id == PlaylistAssetMembership.source_playlist_id)
            .join(SourcePlaylistStyle, SourcePlaylistStyle.source_playlist_id == SourcePlaylist.id)
            .where(Asset.generation_id.in_(generation_ids))
            .distinct()
            .order_by(SourcePlaylist.original_name, SourcePlaylistStyle.value)
        ):
            inherited[generation_id].append(
                {
                    "value": value,
                    "source_playlist_id": playlist_id,
                    "source_playlist_name": playlist_name,
                    "source": source,
                    "provenance": provenance,
                }
            )
    effective: dict[str, list[str]] = {}
    for generation_id in generation_ids:
        values: list[str] = []
        seen: set[str] = set()
        for value in direct[generation_id] + [item["value"] for item in inherited[generation_id]]:
            if value.casefold() not in seen:
                seen.add(value.casefold())
                values.append(value)
        effective[generation_id] = values
    return direct, inherited, effective


def _annotation_state(session: Session, generation: Generation) -> dict[str, Any]:
    effective_types, _seeded_types = _effective_type_values(session, [generation.id])
    return {
        "personal_rating": generation.personal_rating,
        "types": effective_types[generation.id],
        "background_to_stunner": generation.background_to_stunner,
        "suno_version": generation.suno_version,
        "version_source": generation.version_source,
        "version_confidence": generation.version_confidence,
        "version_explanation": generation.version_explanation,
        "notes": generation.notes,
        **_tag_state(session, generation.id),
    }


def _history_summary(before: dict[str, Any], after: dict[str, Any], action: str) -> str:
    labels = {
        "personal_rating": "rating", "types": "types", "background_to_stunner": "background-to-stunner", "suno_version": "version",
        "notes": "notes", "styles": "styles", "primary_style": "primary style", "moods": "moods", "issues": "issues",
    }
    changed = [label for key, label in labels.items() if before.get(key) != after.get(key)]
    prefix = "Undid latest edit" if action == "undo" else "Updated"
    return f"{prefix}: {', '.join(changed)}" if changed else ("Undo made no changes" if action == "undo" else "No annotation changes")


def _stream_file_range(path: Path, start: int, length: int) -> Iterator[bytes]:
    """Yield a finite byte range without buffering the requested media in memory."""
    with path.open("rb") as media:
        media.seek(start)
        remaining = length
        while remaining:
            chunk = media.read(min(STREAM_CHUNK_BYTES, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _serialize_scan(scan: ScanRun) -> dict[str, Any]:
    return {
        "id": scan.id,
        "library_root_id": scan.library_root_id,
        "mode": scan.mode,
        "status": scan.status,
        "selector_seed": scan.selector_seed,
        "sample_limit": scan.sample_limit,
        "started_at": scan.started_at,
        "finished_at": scan.finished_at,
        "report": scan.report,
        "error": scan.error,
    }


def _effective_type_values(session: Session, generation_ids: list[str]) -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    """Return effective values and immutable seeded/evidence values for each generation."""
    seeded: dict[str, set[int]] = {generation_id: set() for generation_id in generation_ids}
    overrides: dict[str, dict[int, bool]] = {generation_id: {} for generation_id in generation_ids}
    if generation_ids:
        for generation_id, type_value in session.execute(
            select(GenerationType.generation_id, GenerationType.type_value)
            .where(GenerationType.generation_id.in_(generation_ids), GenerationType.type_value.in_(range(6)))
            .distinct()
        ):
            seeded[generation_id].add(type_value)
        for generation_id, type_value, included in session.execute(
            select(GenerationTypeOverride.generation_id, GenerationTypeOverride.type_value, GenerationTypeOverride.included)
            .where(GenerationTypeOverride.generation_id.in_(generation_ids))
        ):
            overrides[generation_id][type_value] = included
    effective: dict[str, list[int]] = {}
    seeded_lists: dict[str, list[int]] = {}
    for generation_id in generation_ids:
        seeded_lists[generation_id] = sorted(seeded[generation_id])
        effective[generation_id] = [
            type_value
            for type_value in range(6)
            if overrides[generation_id].get(type_value, type_value in seeded[generation_id])
        ]
    return effective, seeded_lists


def _serialize_generation_detail(session: Session, generation: Generation) -> dict[str, Any]:
    effective_types, seeded_types = _effective_type_values(session, [generation.id])
    tag_state = _tag_state(session, generation.id)
    direct_styles, inherited_styles, effective_styles = _effective_style_values(session, [generation.id])
    source_rows = session.execute(
        select(SourcePlaylist.id, SourcePlaylist.original_name)
        .join(PlaylistAssetMembership, PlaylistAssetMembership.source_playlist_id == SourcePlaylist.id)
        .join(Asset, Asset.id == PlaylistAssetMembership.asset_id)
        .where(Asset.generation_id == generation.id)
        .distinct()
        .order_by(SourcePlaylist.original_name)
    ).all()
    available = any(asset.available for asset in generation.assets)
    duration_ms = next(
        (asset.duration_ms for asset in generation.assets if asset.available and asset.duration_ms is not None),
        next((asset.duration_ms for asset in generation.assets if asset.duration_ms is not None), None),
    )
    return {
        "id": generation.id,
        "suno_uuid": generation.suno_uuid,
        "title": generation.title,
        "personal_rating": generation.personal_rating,
        "annotation_revision": generation.annotation_revision,
        "types": effective_types[generation.id],
        "seeded_types": seeded_types[generation.id],
        "background_to_stunner": generation.background_to_stunner,
        "suno_version": generation.suno_version,
        "version_source": generation.version_source,
        "version_confidence": generation.version_confidence,
        "version_explanation": generation.version_explanation,
        "notes": generation.notes,
        **tag_state,
        # ``styles`` remains the historic direct GenerationUserTag contract.
        # The two explicit fields let callers present inherited playlist
        # defaults without misrepresenting them as direct annotations.
        "direct_styles": direct_styles[generation.id],
        "inherited_styles": inherited_styles[generation.id],
        "effective_styles": effective_styles[generation.id],
        "asset_count": len(generation.assets),
        "available": available,
        "availability": "online" if available else "offline",
        "duration_ms": duration_ms,
        "source_playlist_ids": [source_id for source_id, _name in source_rows],
        "source_playlist_names": [name for _source_id, name in source_rows],
        "assets": [
            {"id": asset.id, "filename": asset.filename, "duration_ms": asset.duration_ms, "available": asset.available}
            for asset in generation.assets
        ],
    }


def _range_or_416(header: str | None, size: int) -> tuple[int, int] | None:
    if not header:
        return None
    matched = RANGE_RE.fullmatch(header.strip())
    if not matched:
        raise HTTPException(status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE, headers={"Content-Range": f"bytes */{size}"})
    raw_start, raw_end = matched.groups()
    if not raw_start and not raw_end:
        raise HTTPException(status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE, headers={"Content-Range": f"bytes */{size}"})
    if not raw_start:
        length = int(raw_end)
        if length <= 0:
            raise HTTPException(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        start, end = max(size - length, 0), size - 1
    else:
        start = int(raw_start)
        end = int(raw_end) if raw_end else size - 1
    if size <= 0 or start >= size or start > end:
        raise HTTPException(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    return start, min(end, size - 1)


def _normalize_collection_text(value: str | None, *, field: str) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if field == "name" and not normalized:
        raise HTTPException(status_code=422, detail="collection name cannot be blank")
    return normalized or None


def _normalize_collection_aliases(values: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for value in values:
        alias = _normalize_collection_text(value, field="alias")
        if not alias:
            raise HTTPException(status_code=422, detail="collection aliases cannot be blank")
        if len(alias) > 255:
            raise HTTPException(status_code=422, detail="collection aliases must be at most 255 characters")
        key = alias.casefold()
        if key in seen:
            raise HTTPException(status_code=422, detail="collection aliases must be unique ignoring case")
        seen.add(key)
        normalized.append(alias)
    return normalized


def _collection_state(session: Session, collection: Collection) -> dict[str, Any]:
    aliases = session.scalars(
        select(CollectionAlias.alias)
        .where(CollectionAlias.collection_id == collection.id)
        .order_by(CollectionAlias.alias)
    ).all()
    members = session.scalars(
        select(CollectionGenerationMembership.generation_id)
        .where(CollectionGenerationMembership.collection_id == collection.id)
        .order_by(CollectionGenerationMembership.position)
    ).all()
    lineage = session.execute(
        select(CollectionLineage.related_collection_id, CollectionLineage.relation)
        .where(CollectionLineage.collection_id == collection.id)
        .order_by(CollectionLineage.relation, CollectionLineage.related_collection_id)
    ).all()
    return {
        "name": collection.name,
        "description": collection.description,
        "purpose": collection.purpose,
        "parent_collection_id": collection.parent_collection_id,
        "aliases": aliases,
        "generation_ids": members,
        "lineage": [{"related_collection_id": related_id, "relation": relation} for related_id, relation in lineage],
        "archived": collection.archived_at is not None,
    }


def _validate_collection_parent(session: Session, collection_id: str, parent_id: str | None) -> None:
    if parent_id is None:
        return
    if parent_id == collection_id:
        raise HTTPException(status_code=422, detail="a collection cannot be its own parent")
    current = session.get(Collection, parent_id)
    if not current:
        raise HTTPException(status_code=422, detail="parent collection not found")
    seen: set[str] = set()
    while current:
        if current.id == collection_id:
            raise HTTPException(status_code=422, detail="parent would create a collection hierarchy cycle")
        if current.id in seen:
            raise HTTPException(status_code=422, detail="existing collection hierarchy has a cycle")
        seen.add(current.id)
        current = session.get(Collection, current.parent_collection_id) if current.parent_collection_id else None


def _validate_collection_lineage(session: Session, collection_id: str, lineage: list[dict[str, str]]) -> None:
    seen: set[tuple[str, str]] = set()
    for item in lineage:
        related_id, relation = item["related_collection_id"], item["relation"]
        if related_id == collection_id:
            raise HTTPException(status_code=422, detail="a collection cannot have lineage to itself")
        if (related_id, relation) in seen:
            raise HTTPException(status_code=422, detail="duplicate collection lineage link")
        seen.add((related_id, relation))
        if not session.get(Collection, related_id):
            raise HTTPException(status_code=422, detail="related collection not found")


def _serialize_collection(session: Session, collection: Collection, *, include_members: bool) -> dict[str, Any]:
    state = _collection_state(session, collection)
    lineage = session.scalars(
        select(CollectionLineage)
        .where(CollectionLineage.collection_id == collection.id)
        .order_by(CollectionLineage.relation, CollectionLineage.related_collection_id, CollectionLineage.id)
    ).all()
    document: dict[str, Any] = {
        "id": collection.id,
        "name": collection.name,
        "description": collection.description,
        "purpose": collection.purpose,
        "parent_collection_id": collection.parent_collection_id,
        "aliases": state["aliases"],
        # The deletion endpoint takes a lineage-link ID.  Expose it here so a
        # client never needs database access to edit a collection it created.
        # Event snapshots deliberately retain only semantic lineage state;
        # undo recreates links and their database IDs may change.
        "lineage": [
            {"id": link.id, "related_collection_id": link.related_collection_id, "relation": link.relation}
            for link in lineage
        ],
        "archived_at": collection.archived_at,
        "revision": collection.revision,
        "member_count": len(state["generation_ids"]),
        "created_at": collection.created_at,
        "updated_at": collection.updated_at,
    }
    if include_members:
        members = session.scalars(
            select(CollectionGenerationMembership)
            .where(CollectionGenerationMembership.collection_id == collection.id)
            .order_by(CollectionGenerationMembership.position)
        ).all()
        generations = {
            generation.id: generation
            for generation in session.scalars(
                select(Generation).options(selectinload(Generation.assets)).where(
                    Generation.id.in_([item.generation_id for item in members])
                )
            ).all()
        } if members else {}
        document["members"] = [
            {"position": item.position, "generation": _serialize_generation_detail(session, generations[item.generation_id])}
            for item in members
        ]
    return document


def _claim_collection_revision(session: Session, collection: Collection, expected_revision: int) -> None:
    claimed = session.execute(
        update(Collection)
        .where(Collection.id == collection.id, Collection.revision == expected_revision)
        .values(revision=Collection.revision + 1)
    )
    if claimed.rowcount != 1:
        session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="collection revision is stale")
    session.flush()
    session.refresh(collection)


def _verify_collection_revision(session: Session, collection: Collection, expected_revision: int) -> None:
    verified = session.execute(
        update(Collection)
        .where(Collection.id == collection.id, Collection.revision == expected_revision)
        .values(revision=Collection.revision, updated_at=Collection.updated_at)
    )
    if verified.rowcount != 1:
        session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="collection revision is stale")


def _record_collection_event(
    session: Session, collection: Collection, *, action: str, before: dict[str, Any], after: dict[str, Any]
) -> None:
    session.add(CollectionEvent(
        collection_id=collection.id,
        revision=collection.revision,
        action=action,
        before_state=before,
        after_state=after,
    ))


def _replace_collection_state(session: Session, collection: Collection, state: dict[str, Any]) -> None:
    """Apply a previously captured user-owned state; used only by collection undo."""
    _validate_collection_parent(session, collection.id, state["parent_collection_id"])
    _validate_collection_lineage(session, collection.id, state["lineage"])
    generation_ids = state["generation_ids"]
    if len(generation_ids) != len(set(generation_ids)):
        raise HTTPException(status_code=422, detail="collection history contains duplicate members")
    existing_generations = set(session.scalars(select(Generation.id).where(Generation.id.in_(generation_ids))).all()) if generation_ids else set()
    if existing_generations != set(generation_ids):
        raise HTTPException(status_code=422, detail="collection history references a missing generation")
    collection.name = state["name"]
    collection.description = state["description"]
    collection.purpose = state["purpose"]
    collection.parent_collection_id = state["parent_collection_id"]
    collection.archived_at = datetime.now(timezone.utc) if state["archived"] else None
    session.execute(delete(CollectionAlias).where(CollectionAlias.collection_id == collection.id))
    session.execute(delete(CollectionGenerationMembership).where(CollectionGenerationMembership.collection_id == collection.id))
    session.execute(delete(CollectionLineage).where(CollectionLineage.collection_id == collection.id))
    for alias in state["aliases"]:
        session.add(CollectionAlias(collection_id=collection.id, alias=alias))
    for position, generation_id in enumerate(generation_ids):
        session.add(CollectionGenerationMembership(collection_id=collection.id, generation_id=generation_id, position=position))
    for item in state["lineage"]:
        session.add(CollectionLineage(collection_id=collection.id, **item))


def create_app(
    database_url: str | None = None,
    *,
    backup_directory: Path | None = None,
    export_directory: Path | None = None,
    backup_retention_count: int | None = None,
    app_settings: Settings | None = None,
    lan_security: LanSecuritySettings | None = None,
    lan_clock: Callable[[], float] | None = None,
    telegram_config_path: Path | None = None,
    telegram_clock: Callable[[], datetime] | None = None,
    telegram_transport_factory: Callable[[TelegramConfiguration], TelegramTransport] | None = None,
    telegram_sleeper: Callable[[float], None] | None = None,
    telegram_daily_clock: Callable[[], datetime] | None = None,
    telegram_daily_sleeper: Callable[[float], None] | None = None,
) -> FastAPI:
    active_settings = app_settings or settings
    active_database_url = database_url or active_settings.resolved_database_url
    # A test or one-off catalog URL should not spill artifacts into the main
    # project data directory.  The normal application keeps both project-local.
    catalog_parent = sqlite_database_path(active_database_url).parent
    active_backup_directory = backup_directory or (active_settings.resolved_backup_dir if database_url is None else catalog_parent / "backups")
    active_export_directory = export_directory or (active_settings.resolved_export_dir if database_url is None else catalog_parent / "exports")
    active_retention_count = backup_retention_count if backup_retention_count is not None else active_settings.backup_retention_count
    if active_retention_count < 1:
        raise ValueError("backup_retention_count must be at least 1")
    # Every app instance owns and disposes its engine, including the normal
    # production path that resolves its database URL from local settings.
    engine = build_engine(active_database_url)
    session_factory: sessionmaker[Session] = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)
    active_lan_security = lan_security or LanSecuritySettings(
        enabled=active_settings.lan_mode,
        pin_hash=active_settings.lan_pin_hash,
        session_ttl_seconds=active_settings.lan_session_ttl_seconds,
        login_max_attempts=active_settings.lan_login_max_attempts,
        login_window_seconds=active_settings.lan_login_window_seconds,
        login_lockout_seconds=active_settings.lan_login_lockout_seconds,
    )
    if active_lan_security.enabled and not is_valid_pin_hash(active_lan_security.pin_hash):
        raise ValueError("LAN mode requires a valid SIRENA_LAN_PIN_HASH; run python -m app.provision_pin first")
    authenticator = LanAuthenticator(active_lan_security, **({"clock": lan_clock} if lan_clock else {}))
    telegram_configuration = TelegramConfiguration(
        telegram_config_path or PROJECT_DIR / ".env",
        active_settings.telegram_bot_token,
    )
    telegram_pairing = TelegramPairingService(
        telegram_configuration,
        **({"clock": telegram_clock} if telegram_clock else {}),
    )
    telegram_audio_preparer = TelegramAudioPreparer.from_settings(active_settings)
    def telegram_listening_url(generation_id: str) -> str | None:
        configured_url = active_settings.telegram_listening_base_url
        if not configured_url:
            return None
        parsed = urlsplit(configured_url)
        hostname = (parsed.hostname or "").casefold()
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or hostname in {"localhost", "::1"}
            or hostname.startswith("127.")
        ):
            return None
        return f"{configured_url.rstrip('/')}/api/generations/{quote(generation_id, safe='')}/stream"

    def telegram_card(position: int, generation: dict[str, Any]) -> tuple[str, bool]:
        title = generation.get("title") or "Untitled Sirena track"
        lines = [f"Daily 10 — {position}/10", str(title)]
        suno_uuid = generation.get("suno_uuid")
        if isinstance(suno_uuid, str) and re.fullmatch(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}", suno_uuid):
            lines.append(f"Suno: https://suno.com/song/{suno_uuid.lower()}")
        listening_url = telegram_listening_url(str(generation["id"]))
        if listening_url:
            lines.append(f"Listen in Sirena: {listening_url}")
        return "\n".join(lines), listening_url is not None

    def telegram_action_id() -> str:
        """Opaque callback data; random and comfortably below 64 bytes."""
        return secrets.token_urlsafe(18)

    def telegram_pairing_for_event(session: Session, *, chat_id: int, user_id: int) -> TelegramChatPairing | None:
        pairing = session.scalar(select(TelegramChatPairing).where(TelegramChatPairing.chat_id == str(chat_id)))
        return pairing if pairing and pairing.status == "approved" and pairing.user_id == str(user_id) else None

    def telegram_keyboard(session: Session, card: TelegramDailyCard) -> list[list[dict[str, str]]]:
        actions = session.scalars(
            select(TelegramCallbackAction)
            .where(TelegramCallbackAction.card_id == card.id, TelegramCallbackAction.processed_at.is_(None))
            .order_by(TelegramCallbackAction.action_kind, TelegramCallbackAction.action_value, TelegramCallbackAction.id)
        ).all()
        grouped: dict[str, list[TelegramCallbackAction]] = {}
        for action in actions:
            grouped.setdefault(action.action_kind, []).append(action)
        button = lambda action, label: {"text": label, "callback_data": action.id}
        rows: list[list[dict[str, str]]] = []
        if grouped.get("rating"):
            rows.append([button(item, f"★{item.action_value}") for item in grouped["rating"]])
        if grouped.get("type_toggle"):
            type_buttons = [button(item, f"T{item.action_value}") for item in grouped["type_toggle"]]
            rows.extend([type_buttons[:3], type_buttons[3:]])
        if grouped.get("background"):
            rows.append([button(item, f"B{item.action_value}") for item in grouped["background"]])
        utility: list[dict[str, str]] = []
        if grouped.get("complete"):
            utility.append(button(grouped["complete"][0], "Complete"))
        if grouped.get("add_note"):
            utility.append(button(grouped["add_note"][0], "Add note"))
        if utility:
            rows.append(utility)
        return rows

    def telegram_prepare_card(
        session: Session, *, pairing: TelegramChatPairing, batch_id: str, daily_date: str,
        generation: dict[str, Any], text: str,
    ) -> dict[str, Any]:
        card = session.scalar(select(TelegramDailyCard).where(
            TelegramDailyCard.pairing_id == pairing.id,
            TelegramDailyCard.organize_batch_id == batch_id,
            TelegramDailyCard.generation_id == generation["id"],
        ))
        if card is None:
            expires_at = datetime.now(timezone.utc) + timedelta(hours=24)
            card = TelegramDailyCard(
                pairing_id=pairing.id, organize_batch_id=batch_id, daily_date=daily_date,
                generation_id=generation["id"], expected_annotation_revision=generation["annotation_revision"], expires_at=expires_at,
            )
            session.add(card)
            session.flush()
            for kind, values in (("rating", range(1, 6)), ("type_toggle", range(0, 6)), ("background", range(1, 8)), ("complete", [None]), ("add_note", [None])):
                for value in values:
                    session.add(TelegramCallbackAction(
                        id=telegram_action_id(), card_id=card.id, action_kind=kind, action_value=value,
                        expected_annotation_revision=card.expected_annotation_revision, expires_at=expires_at,
                    ))
            session.flush()
        return {
            "card_id": card.id, "pairing_id": pairing.id, "chat_id": pairing.chat_id,
            "telegram_message_id": card.telegram_message_id, "text": text,
            "inline_keyboard": telegram_keyboard(session, card),
        }

    def telegram_audio_source(session: Session, generation_id: str) -> TelegramAudioSource | None:
        """Find one current, root-confined source by immutable catalog identity."""
        assets = session.scalars(
            select(Asset)
            .where(Asset.generation_id == generation_id, Asset.available.is_(True))
            .order_by(Asset.id)
        ).all()
        for asset in assets:
            root = session.get(LibraryRoot, asset.library_root_id)
            if root is None:
                continue
            try:
                candidate = safe_asset_path(root, asset.relative_path)
                observed = candidate.stat()
            except (OSError, ValueError):
                continue
            # Do not use an asset whose current bytes are no longer the source
            # Sirena scanned. The preparation layer repeats this check before
            # and after FFmpeg as its mutation-safety boundary.
            if not candidate.is_file() or observed.st_size != asset.file_size or observed.st_mtime_ns != asset.mtime_ns:
                continue
            return TelegramAudioSource(
                generation_id=generation_id,
                asset_id=asset.id,
                source_path=candidate,
                file_size=asset.file_size,
                mtime_ns=asset.mtime_ns,
                content_hash=asset.content_hash,
            )
        return None

    def telegram_audio_metadata(title: object) -> tuple[str, str]:
        """Make Telegram audio metadata useful without exposing source names."""
        display_title = " ".join(str(title or "Untitled Sirena track").split())[:128] or "Untitled Sirena track"
        # Multipart headers must be simple ASCII and never contain a path or a
        # source filename. The result is only a display/download filename.
        filename_stem = re.sub(r"[^A-Za-z0-9._ -]+", " ", display_title)
        filename_stem = re.sub(r"\s+", " ", filename_stem).strip(" .")[:80] or "sirena-track"
        return display_title, f"{filename_stem}.mp3"

    def telegram_prepare_audio(session: Session, generation_id: str, text: str, title: object) -> tuple[dict[str, Any] | None, str | None]:
        """Return an opt-in attachment descriptor or a redacted text fallback reason."""
        if not active_settings.telegram_audio_upload_enabled:
            return None, None
        # Telegram limits audio captions to 1,024 characters. Reserve room
        # for the post-rating confirmation caption used by callbacks.
        if len(text) > 990:
            return None, "the Daily 10 card is too long for an audio caption"
        source = telegram_audio_source(session, generation_id)
        if source is None:
            return None, "no current catalog source was available"
        try:
            prepared_audio = telegram_audio_preparer.prepare(source)
        except TelegramAudioError:
            # The preparer deliberately supplies generic errors, but delivery
            # reporting stays even more compact and never repeats a converter
            # command or a local path.
            return None, "the local MP3 converter could not prepare this track"
        upload = session.get(TelegramAudioUpload, prepared_audio.cache_key)
        current_bot = telegram_configuration.bot_identity_fingerprint()
        audio_title, audio_filename = telegram_audio_metadata(title)
        return {
            "audio": upload.telegram_file_id if upload is not None and upload.bot_token_fingerprint == current_bot else prepared_audio.path,
            # Retain the project-local derived cache path only in process. It
            # enables one safe re-upload if Telegram rejects a stale file ID;
            # paths are never persisted or returned by an API.
            "audio_upload_path": prepared_audio.path,
            "audio_cache_key": prepared_audio.cache_key,
            "audio_asset_id": source.asset_id,
            "audio_size_bytes": prepared_audio.size_bytes,
            "audio_bot_fingerprint": current_bot,
            "audio_title": audio_title,
            "audio_performer": "GreySkrene",
            "audio_filename": audio_filename,
        }, None

    def telegram_refresh_card_actions(session: Session, card: TelegramDailyCard, revision: int) -> None:
        card.expected_annotation_revision = revision
        session.execute(
            update(TelegramCallbackAction)
            .where(TelegramCallbackAction.card_id == card.id, TelegramCallbackAction.processed_at.is_(None))
            .values(expected_annotation_revision=revision)
        )

    def telegram_is_expired(value: datetime, now: datetime) -> bool:
        value_utc = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        return value_utc <= now

    def telegram_callback_handler(session: Session, event: dict[str, Any]) -> dict[str, Any]:
        """Apply an identity-bound opaque interaction in the caller's transaction."""
        action_id = event.get("data")
        if not isinstance(action_id, str) or len(action_id) > 64:
            return {"disposition": "unknown_action", "answer": "This control is no longer available."}
        action = session.get(TelegramCallbackAction, action_id)
        if action is None:
            return {"disposition": "unknown_action", "answer": "This control is no longer available."}
        card = session.get(TelegramDailyCard, action.card_id)
        if card is None:
            return {"disposition": "unknown_card", "answer": "This card is no longer available."}
        pairing = telegram_pairing_for_event(session, chat_id=event["chat_id"], user_id=event["user_id"])
        if pairing is None or pairing.id != card.pairing_id or card.telegram_message_id != event.get("message_id"):
            # Do not consume a real user's action because an unapproved or
            # mismatched identity presented its opaque identifier.
            return {"disposition": "denied", "answer": "This card is not available here."}
        if action.processed_at is not None:
            return {"disposition": "replay", "answer": "Already saved."}
        now = datetime.now(timezone.utc)
        if telegram_is_expired(action.expires_at, now) or telegram_is_expired(card.expires_at, now):
            action.processed_at, action.result = now, "expired"
            return {"disposition": "expired", "answer": "This Daily 10 card has expired."}
        batch = session.get(OrganizeBatch, card.organize_batch_id)
        item = session.scalar(select(OrganizeBatchItem).where(
            OrganizeBatchItem.organize_batch_id == card.organize_batch_id,
            OrganizeBatchItem.generation_id == card.generation_id,
        ))
        generation = session.get(Generation, card.generation_id)
        if (
            batch is None or item is None or generation is None
            or not isinstance(batch.filters, dict) or batch.filters.get("daily_date") != card.daily_date
            or action.expected_annotation_revision != card.expected_annotation_revision
            or generation.annotation_revision != action.expected_annotation_revision
        ):
            action.processed_at, action.result = now, "stale"
            return {"disposition": "stale", "answer": "This card is out of date; use Sirena to refresh it."}
        try:
            if action.action_kind == "rating":
                updated = patch_generation_annotation(
                    card.generation_id,
                    GenerationAnnotationPatch(expected_revision=action.expected_annotation_revision, personal_rating=action.action_value),
                    session,
                    _event_action="telegram_rating",
                    _commit=False,
                )
            elif action.action_kind == "type_toggle":
                current = set(_annotation_state(session, generation)["types"])
                if action.action_value in current:
                    current.remove(action.action_value)
                else:
                    current.add(action.action_value)
                updated = patch_generation_annotation(
                    card.generation_id,
                    GenerationAnnotationPatch(expected_revision=action.expected_annotation_revision, types=sorted(current)),
                    session,
                    _event_action="telegram_type",
                    _commit=False,
                )
            elif action.action_kind == "background":
                updated = patch_generation_annotation(
                    card.generation_id,
                    GenerationAnnotationPatch(expected_revision=action.expected_annotation_revision, background_to_stunner=action.action_value),
                    session,
                    _event_action="telegram_background",
                    _commit=False,
                )
            elif action.action_kind == "complete":
                update_organize_batch_item(
                    card.organize_batch_id,
                    card.generation_id,
                    OrganizeBatchItemPatch(state="completed"),
                    session,
                    _commit=False,
                )
                updated = _serialize_generation_detail(session, generation)
            elif action.action_kind == "add_note":
                expires_at = card.expires_at.replace(tzinfo=timezone.utc) if card.expires_at.tzinfo is None else card.expires_at.astimezone(timezone.utc)
                # At most one explicit free-form note target per pairing. A
                # reply to a known card remains unambiguous without this flow.
                session.execute(
                    update(TelegramDailyCard)
                    .where(TelegramDailyCard.pairing_id == pairing.id, TelegramDailyCard.id != card.id)
                    .values(note_pending_until=None)
                )
                card.note_pending_until = min(now + timedelta(minutes=15), expires_at)
                action.processed_at, action.result = now, "pending_note"
                return {"disposition": "note_pending", "answer": "Reply to this card with your note."}
            else:
                action.processed_at, action.result = now, "invalid"
                return {"disposition": "invalid", "answer": "This control is unavailable."}
        except HTTPException as error:
            if error.status_code == status.HTTP_409_CONFLICT:
                action.processed_at, action.result = now, "stale"
                return {"disposition": "stale", "answer": "This card is out of date; use Sirena to refresh it."}
            raise
        action.processed_at, action.result = now, "applied"
        revision = int(updated["annotation_revision"])
        telegram_refresh_card_actions(session, card, revision)
        refreshed_text = f"{telegram_card(item.position + 1, updated)[0]}\n\nSaved from Telegram."
        # Audio cards must be edited as captions; text cards retain Telegram's
        # ordinary message editor. Audio eligibility reserved ample caption
        # space, but preserve a defensive cap if a title changed concurrently.
        if card.telegram_message_kind == "audio":
            return {
                "disposition": "applied",
                "answer": "Saved.",
                "edit_caption": refreshed_text[:1024],
                "inline_keyboard": telegram_keyboard(session, card),
            }
        return {
            "disposition": "applied",
            "answer": "Saved.",
            "edit": refreshed_text,
            "inline_keyboard": telegram_keyboard(session, card),
        }

    def deliver_telegram_daily_ten(local_date: str, session: Session) -> dict[str, Any]:
        """Prepare and deliver a stable Daily 10 through the durable card path."""
        if not telegram_worker.is_running:
            raise RuntimeError("start the Telegram worker before sending Daily 10")
        approved_pairings = session.scalars(
            select(TelegramChatPairing).where(TelegramChatPairing.status == "approved").order_by(TelegramChatPairing.id)
        ).all()
        if not approved_pairings:
            raise RuntimeError("approve a Telegram pairing before sending Daily 10")
        daily = get_daily_ten(local_date, session)
        prepared: list[dict[str, Any]] = []
        includes_listening_link = False
        audio_fallbacks = 0
        for pairing in approved_pairings:
            for item in daily["items"]:
                text, includes_link = telegram_card(item["position"] + 1, item["generation"])
                card = telegram_prepare_card(
                    session,
                    pairing=pairing,
                    batch_id=daily["id"],
                    daily_date=local_date,
                    generation=item["generation"],
                    text=text,
                )
                includes_listening_link = includes_listening_link or includes_link
                # A persisted Telegram message ID is the delivery receipt. A
                # command retry sends only cards that still lack that receipt.
                if card["telegram_message_id"] is None:
                    # Keep the source identity in process only. Audio
                    # conversion can take seconds per track and must not run
                    # while the card/action inserts hold SQLite's writer lock.
                    card["_generation_id"] = str(item["generation"]["id"])
                    card["_title"] = item["generation"].get("title")
                    prepared.append(card)
        # Publish the short catalog transaction before any FFmpeg work. The
        # Telegram polling thread can then persist heartbeats and callbacks
        # while Daily 10 audio is prepared.
        session.commit()

        for card in prepared:
            audio, audio_fallback = telegram_prepare_audio(
                session, str(card.pop("_generation_id")), str(card["text"]), card.pop("_title"),
            )
            if audio is not None:
                card.update(audio)
            elif audio_fallback is not None:
                # Text delivery remains useful even when a particular source
                # has gone stale or FFmpeg is unavailable. The aggregate
                # operator warning below makes this explicit.
                audio_fallbacks += 1

        def still_approved(card: dict[str, Any]) -> bool:
            with session_factory() as delivery_session:
                pairing = delivery_session.get(TelegramChatPairing, card["pairing_id"])
                return bool(pairing and pairing.status == "approved" and pairing.chat_id == str(card["chat_id"]))

        prepared_by_id = {str(card["card_id"]): card for card in prepared}

        def record_delivery(card_id: str, message_id: int | None, audio_delivery: Any | None) -> None:
            # Telegram normally returns a message ID. If it does not, retain a
            # deterministic receipt after the successful API call.
            receipt = message_id if message_id is not None else -1
            with session_factory() as delivery_session:
                card = delivery_session.get(TelegramDailyCard, card_id)
                if card is not None and card.telegram_message_id is None:
                    card.telegram_message_id = receipt
                    card.telegram_message_kind = "audio" if audio_delivery is not None else "text"
                attachment = prepared_by_id.get(card_id)
                file_id = getattr(audio_delivery, "file_id", None)
                if attachment is not None and isinstance(file_id, str) and file_id:
                    cache_key = attachment.get("audio_cache_key")
                    asset_id = attachment.get("audio_asset_id")
                    size_bytes = attachment.get("audio_size_bytes")
                    bot_fingerprint = attachment.get("audio_bot_fingerprint")
                    if (
                        isinstance(cache_key, str)
                        and isinstance(asset_id, str)
                        and isinstance(size_bytes, int)
                        and isinstance(bot_fingerprint, str)
                        and card is not None
                    ):
                        cached_upload = delivery_session.get(TelegramAudioUpload, cache_key)
                        if cached_upload is None:
                            delivery_session.add(TelegramAudioUpload(
                                cache_key=cache_key,
                                generation_id=card.generation_id,
                                asset_id=asset_id,
                                telegram_file_id=file_id,
                                telegram_file_unique_id=getattr(audio_delivery, "file_unique_id", None),
                                bot_token_fingerprint=bot_fingerprint,
                                derived_size_bytes=size_bytes,
                            ))
                        elif cached_upload.bot_token_fingerprint != bot_fingerprint or attachment.get("audio_reuploaded") is True:
                            cached_upload.telegram_file_id = file_id
                            cached_upload.telegram_file_unique_id = getattr(audio_delivery, "file_unique_id", None)
                            cached_upload.bot_token_fingerprint = bot_fingerprint
                            cached_upload.derived_size_bytes = size_bytes
                delivery_session.commit()

        try:
            sent = telegram_worker.send_interactive_cards(
                prepared,
                before_send=still_approved,
                on_sent=record_delivery,
                operator_warning=(
                    f"Telegram audio unavailable for {audio_fallbacks} Daily 10 card(s); text cards delivered."
                    if audio_fallbacks else None
                ),
            )
        except TelegramTransportError as error:
            raise RuntimeError("Telegram Daily 10 delivery failed") from error
        response: dict[str, Any] = {
            "date": local_date,
            "approved_chats": len(approved_pairings),
            "cards_sent": len(sent),
            "listening_links_included": includes_listening_link,
        }
        if active_settings.telegram_audio_upload_enabled:
            sent_ids = {card_id for card_id, _message_id in sent}
            response.update({
                "audio_uploads_enabled": True,
                "audio_cards_sent": sum(1 for card in prepared if card["card_id"] in sent_ids and "audio" in card),
                "audio_fallback_cards": audio_fallbacks,
            })
        return response

    def telegram_title_search_reply(session: Session, query: str, *, disposition: str) -> dict[str, str]:
        """Return a bounded, source-redacted text-only title search result."""
        query = " ".join(query.split())[:120]
        if not query:
            return {"disposition": f"{disposition}_usage", "reply": "Try /find followed by part of a song title, for example: /find midnight"}
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        matches = session.scalars(
            select(Generation)
            .options(selectinload(Generation.assets))
            .where(Generation.title.ilike(f"%{escaped}%", escape="\\"))
            .order_by(func.lower(Generation.title), Generation.id)
            .limit(5)
        ).all()
        if not matches:
            return {"disposition": f"{disposition}_empty", "reply": f"No catalog titles matched “{query}”. Try a shorter phrase."}
        lines = [f"Text-only matches for “{query}”:"]
        for generation in matches:
            title = " ".join(str(generation.title or "Untitled Sirena track").split())[:180]
            rating = f"★{generation.personal_rating}" if generation.personal_rating is not None else "unrated"
            availability = "available" if any(asset.available for asset in generation.assets) else "offline"
            lines.append(f"• {title} — {rating}, {availability}")
        return {"disposition": disposition, "reply": "\n".join(lines)}

    def telegram_recommend_reply(
        session: Session,
        *,
        filters: RecommendationFilters | None,
        size: int,
        seed_material: str,
        disposition: str,
        heading: str | None = None,
    ) -> dict[str, str]:
        """Use the existing read-only Explore ranking for a text-only reply."""
        filter_document = filters.model_dump(mode="json", exclude_none=True) if filters else None
        queue = create_explore_queue(
            ExploreQueueCreate(
                seed=f"telegram:{calendar_date.today().isoformat()}:{sha256(seed_material.encode('utf-8')).hexdigest()}",
                size=size,
                filters=ExploreFilters.model_validate(filter_document) if filter_document else None,
            ),
            session,
        )
        items = queue["items"]
        if not items:
            return {"disposition": f"{disposition}_empty", "reply": "No available catalog songs match that request yet. Try another rating, Type, or Background-to-Stunner filter."}
        lines = [heading or "Text-only recommendations:"]
        for item in items:
            generation = item["generation"]
            # Keep even a ten-result reply comfortably below Telegram's
            # 4,096-character sendMessage ceiling.
            title = " ".join(str(generation.get("title") or "Untitled Sirena track").split())[:150]
            reasons = "; ".join(str(reason) for reason in item["match_reasons"])[:120]
            lines.append(f"• {title} — {reasons}")
        lines.append("Use /daily for Sirena's current playable-audio delivery when uploads are enabled.")
        return {"disposition": disposition, "reply": "\n".join(lines)}

    def telegram_collections_reply(session: Session) -> dict[str, str]:
        collections = session.scalars(
            select(Collection).where(Collection.archived_at.is_(None)).order_by(Collection.name, Collection.id).limit(10)
        ).all()
        if not collections:
            return {"disposition": "intent_collections_empty", "reply": "You do not have any active Sirena collections yet."}
        lines = ["Active Sirena collections:"]
        for collection in collections:
            members = session.scalar(
                select(func.count()).select_from(CollectionGenerationMembership).where(
                    CollectionGenerationMembership.collection_id == collection.id
                )
            ) or 0
            lines.append(f"• {collection.name[:160]} — {members} song{'s' if members != 1 else ''}")
        if len(collections) == 10:
            lines.append("Showing the first 10 collections.")
        return {"disposition": "intent_collections", "reply": "\n".join(lines)}

    def telegram_status_reply(session: Session, pairing: TelegramChatPairing) -> dict[str, str]:
        today = calendar_date.today().isoformat()
        delivered = session.scalar(
            select(func.count()).select_from(TelegramDailyCard).where(
                TelegramDailyCard.pairing_id == pairing.id,
                TelegramDailyCard.daily_date == today,
                TelegramDailyCard.telegram_message_id.is_not(None),
            )
        ) or 0
        connection = "connected" if telegram_worker.is_running else "not connected"
        return {
            "disposition": "command_status",
            "reply": f"Sirena is {connection}. Today’s Daily 10: {delivered}/10 cards delivered. Send /daily to send or retry it.",
        }

    def telegram_daily_reply(session: Session, *, disposition: str) -> dict[str, str]:
        try:
            delivery = deliver_telegram_daily_ten(calendar_date.today().isoformat(), session)
        except (HTTPException, RuntimeError):
            return {
                "disposition": f"{disposition}_failed",
                "reply": "I couldn’t send today’s Daily 10. Check the local Sirena Telegram connection, then try /daily again.",
            }
        sent = int(delivery["cards_sent"])
        detail = "No new cards were needed; the existing delivery is already recorded." if sent == 0 else f"Sent {sent} Daily 10 card{'s' if sent != 1 else ''}."
        return {"disposition": disposition, "reply": f"Today’s Daily 10 is ready. {detail}"}

    def telegram_help_reply(*, disposition: str) -> dict[str, str]:
        """Keep slash and plain-language help on one accurate capability list."""
        return {
            "disposition": disposition,
            "reply": (
                "Sirena help:\n"
                "In plain English, ask me to find a title, recommend songs by rating, Type, or Background-to-Stunner, "
                "show collections, check whether Sirena is connected, or send today’s ten.\n\n"
                "Slash commands:\n"
                "/daily — send or retry today’s Daily 10\n"
                "/status — show today’s delivery status\n"
                "/find words — text-only title search\n"
                "/recommend 5 — text-only available rating pick\n"
                "/help — show this message\n\n"
                "Search and recommendation replies are text-only. /daily delivers playable audio when uploads are enabled. "
                "Daily 10 buttons are for grading, completion, and Add note; after you choose Add note, your next message is saved as that note."
            ),
        }

    def telegram_plain_intent_reply(session: Session, pairing: TelegramChatPairing, request: str) -> dict[str, str]:
        """Execute only one already-validated, read-only parser intent."""
        if " ".join(request.split()).casefold() == "help":
            return telegram_help_reply(disposition="intent_help")
        intent: CatalogIntent = interpret_catalog_request(request)
        if intent.action == "clarify":
            return {"disposition": "intent_clarify", "reply": str(intent.clarification)}
        if intent.action == "title_search":
            return telegram_title_search_reply(session, str(intent.query), disposition="intent_find")
        if intent.action == "recommend":
            return telegram_recommend_reply(
                session, filters=intent.filters, size=intent.size, seed_material=request, disposition="intent_recommend",
            )
        if intent.action == "list_collections":
            return telegram_collections_reply(session)
        if intent.action == "status":
            response = telegram_status_reply(session, pairing)
            response["disposition"] = "intent_status"
            return response
        if intent.action == "daily":
            return telegram_daily_reply(session, disposition="intent_daily")
        # CatalogIntent is strict, but retain a closed default if a new action
        # is introduced before this Telegram adapter is consciously updated.
        return {"disposition": "intent_clarify", "reply": "I can find a title or recommend online songs using your ratings, Types, or Background-to-Stunner."}

    def telegram_message_handler(session: Session, event: dict[str, Any]) -> str | dict[str, str]:
        """Handle approved-chat commands, then preserve the existing note flow."""
        pairing = telegram_pairing_for_event(session, chat_id=event["chat_id"], user_id=event["user_id"])
        message = event["message"]
        note = message.get("text")
        if pairing is None or not isinstance(note, str) or not note.strip():
            return "ignored"
        command_match = re.match(r"^\s*/([A-Za-z0-9_]+)(?:@[A-Za-z0-9_]+)?(?:\s+(.*?))?\s*$", note)
        if command_match:
            command = command_match.group(1).casefold()
            argument = (command_match.group(2) or "").strip()
            if command == "help":
                return telegram_help_reply(disposition="command_help")
            if command == "find":
                return telegram_title_search_reply(session, argument, disposition="command_find")
            if command == "recommend":
                if argument not in {"1", "2", "3", "4", "5"}:
                    return {"disposition": "command_recommend_usage", "reply": "Try /recommend followed by a star rating from 1 to 5, for example: /recommend 5"}
                return telegram_recommend_reply(
                    session,
                    filters=RecommendationFilters(personal_rating_floor=int(argument)),
                    size=1,
                    seed_material=f"slash-recommend:{argument}",
                    disposition="command_recommend",
                    heading=f"Today’s text-only ★{argument}+ pick",
                )
            if command == "status":
                return telegram_status_reply(session, pairing)
            if command == "daily":
                return telegram_daily_reply(session, disposition="command_daily")
            return {
                "disposition": "unknown_command",
                "reply": "I don’t know that command yet. Send /help to see what Sirena can do.",
            }
        reply_to = message.get("reply_to_message")
        message_id = reply_to.get("message_id") if isinstance(reply_to, dict) else None
        now = datetime.now(timezone.utc)
        card = None
        if isinstance(message_id, int):
            card = session.scalar(select(TelegramDailyCard).where(
                TelegramDailyCard.pairing_id == pairing.id,
                TelegramDailyCard.telegram_message_id == message_id,
            ))
        if card is None:
            pending_cards = session.scalars(select(TelegramDailyCard).where(
                TelegramDailyCard.pairing_id == pairing.id,
                TelegramDailyCard.note_pending_until.is_not(None),
                TelegramDailyCard.note_pending_until > now,
            ).order_by(TelegramDailyCard.note_pending_until.desc())).all()
            # A direct (non-reply) note is accepted only when the explicit
            # action selected one unambiguous current card.
            card = pending_cards[0] if len(pending_cards) == 1 else None
        # An explicit Add-note target has priority over conversational intent.
        # This preserves the user's free-form note verbatim rather than trying
        # to reinterpret it as a song request.
        if card is None:
            return telegram_plain_intent_reply(session, pairing, note)
        if telegram_is_expired(card.expires_at, now):
            return "ignored"
        generation = session.get(Generation, card.generation_id)
        if generation is None or generation.annotation_revision != card.expected_annotation_revision:
            return "stale"
        existing = generation.notes.strip() if generation.notes else ""
        combined = f"{existing}\n{note.strip()}".strip()[:2000]
        try:
            updated = patch_generation_annotation(
                card.generation_id,
                GenerationAnnotationPatch(expected_revision=card.expected_annotation_revision, notes=combined),
                session,
                _event_action="telegram_note",
                _commit=False,
            )
        except HTTPException as error:
            return "stale" if error.status_code == status.HTTP_409_CONFLICT else "ignored"
        card.note_pending_until = None
        telegram_refresh_card_actions(session, card, int(updated["annotation_revision"]))
        return "note_saved"

    telegram_worker = TelegramLongPollWorker(
        telegram_configuration,
        telegram_pairing,
        session_factory,
        **({"transport_factory": telegram_transport_factory} if telegram_transport_factory else {}),
        **({"clock": telegram_clock} if telegram_clock else {}),
        **({"sleeper": telegram_sleeper} if telegram_sleeper else {}),
        callback_handler=telegram_callback_handler,
        message_handler=telegram_message_handler,
    )

    def deliver_scheduled_telegram_daily_ten(local_date: str) -> None:
        """Give the scheduler its own transaction and preserve card receipts."""
        with session_factory() as delivery_session:
            deliver_telegram_daily_ten(local_date, delivery_session)

    telegram_daily_scheduler = TelegramDailyScheduler(
        enabled=active_settings.telegram_daily_send_enabled,
        delivery_time=active_settings.telegram_daily_send_time,
        worker_running=lambda: telegram_worker.is_running,
        deliver=deliver_scheduled_telegram_daily_ten,
        **({"clock": telegram_daily_clock} if telegram_daily_clock else {}),
        **({"sleeper": telegram_daily_sleeper} if telegram_daily_sleeper else {}),
    )

    def create_durability_snapshot() -> dict[str, Any]:
        created_at = datetime.now(timezone.utc)
        backup = create_sqlite_backup(
            active_database_url,
            active_backup_directory,
            active_retention_count,
            created_at=created_at,
        )
        session = session_factory()
        try:
            export = create_catalog_export(
                session,
                active_export_directory,
                active_retention_count,
                exported_at=created_at,
            )
        finally:
            session.close()
        return {"backup": backup.response(), "export": export.response()}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # A pre-upgrade backup is load-bearing: the real catalog can contain
        # personal annotations, and Alembic 0002 changes that existing file.
        if database_requires_migration(active_database_url):
            create_sqlite_backup(active_database_url, active_backup_directory, active_retention_count)
        upgrade_database(active_database_url)
        create_durability_snapshot()
        if telegram_configuration.configured:
            telegram_worker.start()
            telegram_daily_scheduler.start()
        try:
            yield
        finally:
            telegram_daily_scheduler.stop()
            telegram_worker.stop()
            # A stopped local server must release its SQLite handles before an
            # offline restore can atomically replace the catalog on Windows.
            engine.dispose()

    app = FastAPI(title="Sirena", version="0.1.0", lifespan=lifespan)
    # Safe introspection for tests and operational status; no PIN verifier,
    # session token, or failure counters are attached to application state.
    app.state.lan_mode_enabled = active_lan_security.enabled

    @app.middleware("http")
    async def require_lan_session(request: Request, call_next):
        if not active_lan_security.enabled or not request.url.path.startswith("/api/"):
            return await call_next(request)
        if request.url.path in {"/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout"}:
            return await call_next(request)
        if authenticator.is_authenticated(request.cookies.get(SESSION_COOKIE_NAME)):
            return await call_next(request)
        return JSONResponse(status_code=status.HTTP_401_UNAUTHORIZED, content={"detail": "authentication required"})

    def session_dependency():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()


    @app.get("/api/health")
    def health() -> dict[str, str | int]:
        return {"status": "ok", "service": "sirena", "api_revision": HEALTH_API_REVISION}

    @app.get("/api/auth/status")
    def authentication_status(request: Request) -> dict[str, bool]:
        required = active_lan_security.enabled
        return {
            "required": required,
            "authenticated": not required or authenticator.is_authenticated(request.cookies.get(SESSION_COOKIE_NAME)),
        }

    @app.post("/api/auth/login")
    def login(request: Request, body: LanLoginRequest) -> Response:
        # localhost mode has no authentication barrier and needs no PIN flow.
        if not active_lan_security.enabled:
            return JSONResponse({"required": False, "authenticated": True})
        client_address = request.client.host if request.client else "unknown"
        accepted, token, throttled = authenticator.login(body.pin, client_address)
        if not accepted:
            code = status.HTTP_429_TOO_MANY_REQUESTS if throttled else status.HTTP_401_UNAUTHORIZED
            return JSONResponse(status_code=code, content={"detail": "invalid credentials"})
        response = JSONResponse({"required": True, "authenticated": True})
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=active_lan_security.session_ttl_seconds,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response

    @app.post("/api/auth/logout")
    def logout(request: Request) -> Response:
        authenticator.logout(request.cookies.get(SESSION_COOKIE_NAME))
        response = JSONResponse({"required": active_lan_security.enabled, "authenticated": not active_lan_security.enabled})
        response.delete_cookie(key=SESSION_COOKIE_NAME, httponly=True, samesite="strict", path="/")
        return response

    @app.get("/api/telegram/status")
    def telegram_status(session: Session = Depends(session_dependency)) -> dict[str, Any]:
        """Redacted companion readiness and pairing state for local Settings."""
        response = telegram_pairing.status(session, worker=telegram_worker.status(session))
        response["daily_schedule"] = telegram_daily_scheduler.status()
        response["audio_uploads"] = {"enabled": active_settings.telegram_audio_upload_enabled}
        return response

    @app.put("/api/telegram/config")
    def configure_telegram(payload: TelegramConfigurationUpdate) -> dict[str, bool]:
        try:
            telegram_configuration.set_token(payload.bot_token)
        except ValueError as error:
            # Do not reflect a rejected secret in an error response.
            raise HTTPException(status_code=422, detail=str(error)) from error
        return {"configured": True}

    @app.post("/api/telegram/pairing-code", status_code=status.HTTP_201_CREATED)
    def create_telegram_pairing_code(session: Session = Depends(session_dependency)) -> dict[str, str]:
        if not telegram_worker.is_ready_for_pairing():
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="wait for the Telegram worker to connect before creating a pairing code")
        try:
            code, expires_at = telegram_pairing.create_pairing_code(session)
        except RuntimeError as error:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
        session.commit()
        return {
            "code": code,
            "expires_at": expires_at.isoformat(),
            "instructions": "Open your private bot in Telegram and send /start followed by this one-time code. Approve the resulting request in Sirena before it can receive anything.",
        }

    @app.post("/api/telegram/worker/start")
    def start_telegram_worker(session: Session = Depends(session_dependency)) -> dict[str, object]:
        try:
            telegram_worker.start()
        except RuntimeError as error:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error
        telegram_daily_scheduler.start()
        return telegram_worker.status(session)

    @app.post("/api/telegram/worker/stop")
    def stop_telegram_worker(session: Session = Depends(session_dependency)) -> dict[str, object]:
        if not telegram_daily_scheduler.stop():
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Telegram daily scheduler is still stopping")
        if not telegram_worker.stop():
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Telegram worker is still stopping")
        return telegram_worker.status(session)

    @app.post("/api/telegram/pairings/{pairing_id}/approve")
    def approve_telegram_pairing(pairing_id: str, session: Session = Depends(session_dependency)) -> dict[str, str]:
        pairing = telegram_pairing.approve(session, pairing_id)
        if pairing is None:
            raise HTTPException(status_code=404, detail="pending Telegram pairing not found")
        session.commit()
        return {"id": pairing.id, "status": pairing.status}

    @app.delete("/api/telegram/pairings/{pairing_id}")
    def revoke_telegram_pairing(pairing_id: str, session: Session = Depends(session_dependency)) -> dict[str, str]:
        pairing = telegram_pairing.revoke(session, pairing_id)
        if pairing is None:
            raise HTTPException(status_code=404, detail="active Telegram pairing not found")
        session.commit()
        return {"id": pairing.id, "status": pairing.status}

    @app.post("/api/telegram/daily-10/send")
    def send_telegram_daily_ten(payload: TelegramDailySendRequest, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        try:
            return deliver_telegram_daily_ten(payload.local_date, session)
        except HTTPException:
            raise
        except RuntimeError as error:
            if str(error) == "Telegram Daily 10 delivery failed":
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(error)) from error
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error

    @app.get("/api/durability")
    def durability_status() -> dict[str, Any]:
        def latest(directory: Path, pattern: str) -> str | None:
            if not directory.is_dir():
                return None
            artifacts = [item for item in directory.glob(pattern) if item.is_file()]
            return max(artifacts, key=lambda item: (item.stat().st_mtime_ns, item.name)).name if artifacts else None

        return {
            "backup_retention_count": active_retention_count,
            "latest_backup": latest(active_backup_directory, BACKUP_FILE_GLOB),
            "latest_export": latest(active_export_directory, EXPORT_FILE_GLOB),
        }

    @app.post("/api/durability/snapshot", status_code=status.HTTP_201_CREATED)
    def snapshot_catalog() -> dict[str, Any]:
        """Create a fresh local database backup and portable metadata export."""
        return create_durability_snapshot()

    def get_collection_or_404(session: Session, collection_id: str) -> Collection:
        collection = session.get(Collection, collection_id)
        if not collection:
            raise HTTPException(status_code=404, detail="collection not found")
        return collection

    def require_active_collection(collection: Collection) -> None:
        if collection.archived_at is not None:
            raise HTTPException(status_code=409, detail="collection is archived; unarchive it before editing")

    def set_collection_members(collection: Collection, generation_ids: list[str], session: Session) -> None:
        session.execute(delete(CollectionGenerationMembership).where(CollectionGenerationMembership.collection_id == collection.id))
        for position, generation_id in enumerate(generation_ids):
            session.add(CollectionGenerationMembership(
                collection_id=collection.id,
                generation_id=generation_id,
                position=position,
            ))

    @app.get("/api/collections")
    def list_collections(
        include_archived: bool = False,
        session: Session = Depends(session_dependency),
    ) -> list[dict[str, Any]]:
        query = select(Collection).order_by(Collection.name, Collection.id)
        if not include_archived:
            query = query.where(Collection.archived_at.is_(None))
        return [_serialize_collection(session, collection, include_members=False) for collection in session.scalars(query).all()]

    @app.post("/api/collections", status_code=status.HTTP_201_CREATED)
    def create_collection(payload: CollectionCreate, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        name = _normalize_collection_text(payload.name, field="name")
        assert name is not None
        aliases = _normalize_collection_aliases(payload.aliases)
        collection = Collection(
            name=name,
            description=_normalize_collection_text(payload.description, field="description"),
            purpose=_normalize_collection_text(payload.purpose, field="purpose"),
            parent_collection_id=payload.parent_collection_id,
        )
        session.add(collection)
        session.flush()
        _validate_collection_parent(session, collection.id, payload.parent_collection_id)
        lineage = [item.model_dump() for item in payload.lineage]
        _validate_collection_lineage(session, collection.id, lineage)
        existing_generation_ids = set(session.scalars(
            select(Generation.id).where(Generation.id.in_(payload.generation_ids))
        ).all()) if payload.generation_ids else set()
        if existing_generation_ids != set(payload.generation_ids):
            session.rollback()
            raise HTTPException(status_code=422, detail="generation_ids reference a missing generation")
        for alias in aliases:
            session.add(CollectionAlias(collection_id=collection.id, alias=alias))
        for item in lineage:
            session.add(CollectionLineage(collection_id=collection.id, **item))
        for position, generation_id in enumerate(payload.generation_ids):
            session.add(CollectionGenerationMembership(
                collection_id=collection.id,
                generation_id=generation_id,
                position=position,
            ))
        session.commit()
        return _serialize_collection(session, collection, include_members=True)

    @app.get("/api/collections/{collection_id}")
    def get_collection(collection_id: str, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        return _serialize_collection(session, get_collection_or_404(session, collection_id), include_members=True)

    @app.patch("/api/collections/{collection_id}")
    def patch_collection(
        collection_id: str,
        payload: CollectionPatch,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        collection = get_collection_or_404(session, collection_id)
        require_active_collection(collection)
        before = _collection_state(session, collection)
        after = dict(before)
        if "name" in payload.model_fields_set:
            name = _normalize_collection_text(payload.name, field="name")
            if not name:
                raise HTTPException(status_code=422, detail="collection name cannot be blank")
            after["name"] = name
        if "description" in payload.model_fields_set:
            after["description"] = _normalize_collection_text(payload.description, field="description")
        if "purpose" in payload.model_fields_set:
            after["purpose"] = _normalize_collection_text(payload.purpose, field="purpose")
        if "parent_collection_id" in payload.model_fields_set:
            after["parent_collection_id"] = payload.parent_collection_id
        if "aliases" in payload.model_fields_set:
            after["aliases"] = _normalize_collection_aliases(payload.aliases or [])
        _validate_collection_parent(session, collection.id, after["parent_collection_id"])
        if after == before:
            _verify_collection_revision(session, collection, payload.expected_revision)
            session.commit()
            return _serialize_collection(session, collection, include_members=True)
        _claim_collection_revision(session, collection, payload.expected_revision)
        collection.name = after["name"]
        collection.description = after["description"]
        collection.purpose = after["purpose"]
        collection.parent_collection_id = after["parent_collection_id"]
        if after["aliases"] != before["aliases"]:
            session.execute(delete(CollectionAlias).where(CollectionAlias.collection_id == collection.id))
            for alias in after["aliases"]:
                session.add(CollectionAlias(collection_id=collection.id, alias=alias))
        _record_collection_event(session, collection, action="edit", before=before, after=after)
        session.commit()
        return _serialize_collection(session, collection, include_members=True)

    def change_collection_archive_state(
        collection: Collection,
        expected_revision: int,
        *,
        archived: bool,
        session: Session,
    ) -> dict[str, Any]:
        before = _collection_state(session, collection)
        if before["archived"] == archived:
            _verify_collection_revision(session, collection, expected_revision)
            session.commit()
            return _serialize_collection(session, collection, include_members=True)
        _claim_collection_revision(session, collection, expected_revision)
        collection.archived_at = datetime.now(timezone.utc) if archived else None
        after = _collection_state(session, collection)
        _record_collection_event(session, collection, action="archive" if archived else "unarchive", before=before, after=after)
        session.commit()
        return _serialize_collection(session, collection, include_members=True)

    @app.post("/api/collections/{collection_id}/archive")
    def archive_collection(
        collection_id: str,
        payload: CollectionRevisionRequest,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        return change_collection_archive_state(get_collection_or_404(session, collection_id), payload.expected_revision, archived=True, session=session)

    @app.delete("/api/collections/{collection_id}")
    def delete_collection(
        collection_id: str,
        payload: CollectionRevisionRequest,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        """Archive rather than erase a logical collection and its reversible history."""
        return change_collection_archive_state(get_collection_or_404(session, collection_id), payload.expected_revision, archived=True, session=session)

    @app.post("/api/collections/{collection_id}/unarchive")
    def unarchive_collection(
        collection_id: str,
        payload: CollectionRevisionRequest,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        return change_collection_archive_state(get_collection_or_404(session, collection_id), payload.expected_revision, archived=False, session=session)

    @app.post("/api/collections/{collection_id}/members")
    def add_collection_member(
        collection_id: str,
        payload: CollectionMemberAdd,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        collection = get_collection_or_404(session, collection_id)
        require_active_collection(collection)
        if not session.get(Generation, payload.generation_id):
            raise HTTPException(status_code=404, detail="generation not found")
        before = _collection_state(session, collection)
        if payload.generation_id in before["generation_ids"]:
            raise HTTPException(status_code=409, detail="generation is already a collection member")
        position = payload.position if payload.position is not None else len(before["generation_ids"])
        if position > len(before["generation_ids"]):
            raise HTTPException(status_code=422, detail="member position is outside the collection")
        after = dict(before)
        after["generation_ids"] = [*before["generation_ids"]]
        after["generation_ids"].insert(position, payload.generation_id)
        _claim_collection_revision(session, collection, payload.expected_revision)
        set_collection_members(collection, after["generation_ids"], session)
        _record_collection_event(session, collection, action="add_member", before=before, after=after)
        session.commit()
        return _serialize_collection(session, collection, include_members=True)

    @app.delete("/api/collections/{collection_id}/members/{generation_id}")
    def remove_collection_member(
        collection_id: str,
        generation_id: str,
        payload: CollectionRevisionRequest,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        collection = get_collection_or_404(session, collection_id)
        require_active_collection(collection)
        before = _collection_state(session, collection)
        if generation_id not in before["generation_ids"]:
            raise HTTPException(status_code=404, detail="collection member not found")
        after = dict(before)
        after["generation_ids"] = [item for item in before["generation_ids"] if item != generation_id]
        _claim_collection_revision(session, collection, payload.expected_revision)
        set_collection_members(collection, after["generation_ids"], session)
        _record_collection_event(session, collection, action="remove_member", before=before, after=after)
        session.commit()
        return _serialize_collection(session, collection, include_members=True)

    @app.put("/api/collections/{collection_id}/members/order")
    def reorder_collection_members(
        collection_id: str,
        payload: CollectionMemberOrder,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        collection = get_collection_or_404(session, collection_id)
        require_active_collection(collection)
        before = _collection_state(session, collection)
        if len(payload.generation_ids) != len(set(payload.generation_ids)):
            raise HTTPException(status_code=422, detail="member order contains duplicate generations")
        if set(payload.generation_ids) != set(before["generation_ids"]):
            raise HTTPException(status_code=422, detail="member order must contain exactly the existing members")
        after = dict(before)
        after["generation_ids"] = list(payload.generation_ids)
        if after == before:
            _verify_collection_revision(session, collection, payload.expected_revision)
            session.commit()
            return _serialize_collection(session, collection, include_members=True)
        _claim_collection_revision(session, collection, payload.expected_revision)
        set_collection_members(collection, after["generation_ids"], session)
        _record_collection_event(session, collection, action="reorder_members", before=before, after=after)
        session.commit()
        return _serialize_collection(session, collection, include_members=True)

    @app.post("/api/collections/{collection_id}/lineage")
    def add_collection_lineage(
        collection_id: str,
        payload: CollectionLineageAdd,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        collection = get_collection_or_404(session, collection_id)
        require_active_collection(collection)
        before = _collection_state(session, collection)
        link = {"related_collection_id": payload.related_collection_id, "relation": payload.relation}
        after = dict(before)
        after["lineage"] = [*before["lineage"], link]
        after["lineage"].sort(key=lambda item: (item["relation"], item["related_collection_id"]))
        _validate_collection_lineage(session, collection.id, after["lineage"])
        _claim_collection_revision(session, collection, payload.expected_revision)
        session.add(CollectionLineage(collection_id=collection.id, **link))
        _record_collection_event(session, collection, action="add_lineage", before=before, after=after)
        session.commit()
        return _serialize_collection(session, collection, include_members=True)

    @app.delete("/api/collections/{collection_id}/lineage/{lineage_id}")
    def remove_collection_lineage(
        collection_id: str,
        lineage_id: str,
        payload: CollectionRevisionRequest,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        collection = get_collection_or_404(session, collection_id)
        require_active_collection(collection)
        link = session.get(CollectionLineage, lineage_id)
        if not link or link.collection_id != collection.id:
            raise HTTPException(status_code=404, detail="collection lineage link not found")
        before = _collection_state(session, collection)
        after = dict(before)
        after["lineage"] = [
            item for item in before["lineage"]
            if not (item["related_collection_id"] == link.related_collection_id and item["relation"] == link.relation)
        ]
        _claim_collection_revision(session, collection, payload.expected_revision)
        session.delete(link)
        _record_collection_event(session, collection, action="remove_lineage", before=before, after=after)
        session.commit()
        return _serialize_collection(session, collection, include_members=True)

    @app.get("/api/collections/{collection_id}/history")
    def collection_history(collection_id: str, session: Session = Depends(session_dependency)) -> list[dict[str, Any]]:
        get_collection_or_404(session, collection_id)
        events = session.scalars(
            select(CollectionEvent).where(CollectionEvent.collection_id == collection_id).order_by(CollectionEvent.revision)
        ).all()
        return [
            {"id": event.id, "revision": event.revision, "action": event.action, "before": event.before_state, "after": event.after_state, "created_at": event.created_at}
            for event in events
        ]

    @app.post("/api/collections/{collection_id}/history/undo")
    def undo_latest_collection_event(
        collection_id: str,
        payload: CollectionRevisionRequest,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        collection = get_collection_or_404(session, collection_id)
        latest = session.scalar(
            select(CollectionEvent).where(CollectionEvent.collection_id == collection.id).order_by(CollectionEvent.revision.desc()).limit(1)
        )
        if not latest:
            raise HTTPException(status_code=404, detail="no collection event to undo")
        before = _collection_state(session, collection)
        target = latest.before_state
        _claim_collection_revision(session, collection, payload.expected_revision)
        _replace_collection_state(session, collection, target)
        after = _collection_state(session, collection)
        _record_collection_event(session, collection, action="undo", before=before, after=after)
        session.commit()
        return _serialize_collection(session, collection, include_members=True)

    @app.get("/api/library-roots")
    def list_roots(session: Session = Depends(session_dependency)) -> list[dict[str, Any]]:
        return [
            {"id": root.id, "display_name": root.display_name, "path": root.path, "enabled": root.enabled, "last_seen_at": root.last_seen_at}
            for root in session.scalars(select(LibraryRoot).order_by(LibraryRoot.display_name)).all()
        ]

    @app.post("/api/library-roots", status_code=status.HTTP_201_CREATED)
    def add_root(payload: RootCreate, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        path = str(Path(payload.path).expanduser().resolve(strict=False))
        root = session.scalar(select(LibraryRoot).where(LibraryRoot.path == path))
        if root:
            return {"id": root.id, "display_name": root.display_name, "path": root.path, "enabled": root.enabled}
        root = LibraryRoot(display_name=payload.display_name, path=path)
        session.add(root)
        session.commit()
        return {"id": root.id, "display_name": root.display_name, "path": root.path, "enabled": root.enabled}

    @app.post("/api/scans", status_code=status.HTTP_201_CREATED)
    def begin_scan(payload: ScanRequest, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        if payload.mode == "full" and not active_settings.allow_full_scan:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="full-library scans are disabled; set SIRENA_ALLOW_FULL_SCAN=true to enable them",
            )
        root = session.get(LibraryRoot, payload.library_root_id)
        if not root:
            raise HTTPException(status_code=404, detail="library root not found")
        scan = scan_library(session, root, ScanOptions(mode=payload.mode, sample_limit=payload.sample_limit, selector_seed=payload.selector_seed))
        return _serialize_scan(scan)

    @app.get("/api/scans/{scan_id}")
    def get_scan(scan_id: str, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        scan = session.get(ScanRun, scan_id)
        if not scan:
            raise HTTPException(status_code=404, detail="scan not found")
        return _serialize_scan(scan)

    @app.get("/api/scans/{scan_id}/report")
    def get_scan_report(scan_id: str, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        scan = session.get(ScanRun, scan_id)
        if not scan:
            raise HTTPException(status_code=404, detail="scan not found")
        return {"scan_id": scan.id, "status": scan.status, "report": scan.report or {}, "error": scan.error}

    @app.get("/api/source-playlists")
    def list_source_playlists(
        session: Session = Depends(session_dependency),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=100, ge=1, le=500),
        search: str | None = None,
    ) -> dict[str, Any]:
        """List source playlists in bounded pages without losing full-catalog search."""
        playlist_filter = select(SourcePlaylist.id)
        if search and (needle := search.strip()):
            pattern = f"%{needle}%"
            playlist_filter = playlist_filter.where(
                or_(
                    SourcePlaylist.original_name.ilike(pattern),
                    SourcePlaylist.local_folder.ilike(pattern),
                    SourcePlaylist.original_url.ilike(pattern),
                )
            )
        total = session.scalar(select(func.count()).select_from(playlist_filter.subquery())) or 0
        rows = session.execute(
            select(
                SourcePlaylist,
                func.count(PlaylistAssetMembership.id),
                func.count(func.distinct(Asset.generation_id)),
            )
            .outerjoin(PlaylistAssetMembership, PlaylistAssetMembership.source_playlist_id == SourcePlaylist.id)
            .outerjoin(Asset, Asset.id == PlaylistAssetMembership.asset_id)
            .where(SourcePlaylist.id.in_(playlist_filter))
            .group_by(SourcePlaylist.id)
            .order_by(SourcePlaylist.original_name)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        playlist_ids = [playlist.id for playlist, _asset_count, _generation_count in rows]
        assignments: dict[str, list[dict[str, Any]]] = {playlist_id: [] for playlist_id in playlist_ids}
        if playlist_ids:
            for assignment in session.scalars(
                select(SourcePlaylistStyle)
                .where(SourcePlaylistStyle.source_playlist_id.in_(playlist_ids))
                .order_by(SourcePlaylistStyle.value)
            ):
                assignments[assignment.source_playlist_id].append(
                    {
                        "id": assignment.id,
                        "value": assignment.value,
                        "source": assignment.source,
                        "provenance": assignment.provenance,
                        "created_at": assignment.created_at,
                    }
                )
        items = [
            {
                "id": playlist.id,
                "original_name": playlist.original_name,
                "original_url": playlist.original_url,
                "local_folder": playlist.local_folder,
                "is_type_seed": playlist.is_type_seed,
                "style_revision": playlist.style_revision,
                "styles": [assignment["value"] for assignment in assignments[playlist.id]],
                "style_assignments": assignments[playlist.id],
                "asset_count": asset_count,
                "generation_count": generation_count,
            }
            for playlist, asset_count, generation_count in rows
        ]
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": (total + page_size - 1) // page_size,
        }

    @app.patch("/api/source-playlists/{playlist_id}/styles")
    def patch_source_playlist_styles(
        playlist_id: str,
        payload: SourcePlaylistStylePatch,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        """Set local default styles without changing imported playlist identity or media."""
        playlist = session.get(SourcePlaylist, playlist_id)
        if playlist is None:
            raise HTTPException(status_code=404, detail="source playlist not found")
        existing = session.scalars(
            select(SourcePlaylistStyle).where(SourcePlaylistStyle.source_playlist_id == playlist_id)
        ).all()
        existing_by_key = {assignment.value.casefold(): assignment for assignment in existing}
        requested_by_key = {value.casefold(): value for value in payload.styles}
        changed = set(existing_by_key) != set(requested_by_key)

        # Compare-and-swap also protects a no-op from being accepted against a
        # stale view.  Scanner writes deliberately never touch style_revision.
        if changed:
            claimed = session.execute(
                update(SourcePlaylist)
                .where(SourcePlaylist.id == playlist_id, SourcePlaylist.style_revision == payload.expected_revision)
                .values(style_revision=SourcePlaylist.style_revision + 1)
            )
        else:
            claimed = session.execute(
                update(SourcePlaylist)
                .where(SourcePlaylist.id == playlist_id, SourcePlaylist.style_revision == payload.expected_revision)
                .values(style_revision=SourcePlaylist.style_revision, updated_at=SourcePlaylist.updated_at)
            )
        if claimed.rowcount != 1:
            session.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="source playlist style revision is stale")

        if changed:
            for key, assignment in existing_by_key.items():
                if key not in requested_by_key:
                    session.delete(assignment)
            for key, value in requested_by_key.items():
                if key not in existing_by_key:
                    session.add(
                        SourcePlaylistStyle(
                            source_playlist_id=playlist_id,
                            value=value,
                            source="manual",
                            provenance="Manually assigned in Sirena to this source playlist.",
                        )
                    )
        session.commit()
        refreshed = session.get(SourcePlaylist, playlist_id)
        assert refreshed is not None
        current = session.scalars(
            select(SourcePlaylistStyle)
            .where(SourcePlaylistStyle.source_playlist_id == playlist_id)
            .order_by(SourcePlaylistStyle.value)
        ).all()
        return {
            "id": refreshed.id,
            "style_revision": refreshed.style_revision,
            "styles": [assignment.value for assignment in current],
            "style_assignments": [
                {
                    "id": assignment.id,
                    "value": assignment.value,
                    "source": assignment.source,
                    "provenance": assignment.provenance,
                    "created_at": assignment.created_at,
                }
                for assignment in current
            ],
        }

    @app.get("/api/generations")
    def list_generations(
        session: Session = Depends(session_dependency),
        playlist_id: str | None = None,
        search: str | None = None,
        type: int | None = Query(default=None, ge=0, le=5),
        rating: int | None = Query(default=None, ge=1, le=5),
        availability: Literal["online", "offline"] | None = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        """List distinct generations with filters applied before bounded paging."""
        query = select(Generation).options(selectinload(Generation.assets))
        if playlist_id:
            playlist_generation_ids = (
                select(Asset.generation_id)
                .join(PlaylistAssetMembership, PlaylistAssetMembership.asset_id == Asset.id)
                .where(PlaylistAssetMembership.source_playlist_id == playlist_id)
            )
            query = query.where(Generation.id.in_(playlist_generation_ids))
        if search and (needle := search.strip()):
            pattern = f"%{needle}%"
            matching_playlist_generation_ids = (
                select(Asset.generation_id)
                .join(PlaylistAssetMembership, PlaylistAssetMembership.asset_id == Asset.id)
                .join(SourcePlaylist, SourcePlaylist.id == PlaylistAssetMembership.source_playlist_id)
                .where(SourcePlaylist.original_name.ilike(pattern))
            )
            query = query.where(
                or_(
                    Generation.title.ilike(pattern),
                    Generation.suno_uuid.ilike(pattern),
                    Generation.id.ilike(pattern),
                    Generation.id.in_(matching_playlist_generation_ids),
                )
            )
        if type is not None:
            override_for_type = select(GenerationTypeOverride.generation_id).where(
                GenerationTypeOverride.generation_id == Generation.id,
                GenerationTypeOverride.type_value == type,
            )
            seed_for_type = select(GenerationType.generation_id).where(
                GenerationType.generation_id == Generation.id,
                GenerationType.type_value == type,
            )
            query = query.where(
                or_(
                    Generation.id.in_(
                        select(GenerationTypeOverride.generation_id).where(
                            GenerationTypeOverride.type_value == type,
                            GenerationTypeOverride.included.is_(True),
                        )
                    ),
                    # An excluded override masks seeded evidence, while an
                    # absent override leaves it effective.
                    (~exists(override_for_type)) & exists(seed_for_type),
                )
            )
        if rating is not None:
            query = query.where(Generation.personal_rating == rating)
        online_asset_exists = exists(
            select(1).where(Asset.generation_id == Generation.id, Asset.available.is_(True))
        )
        if availability == "online":
            query = query.where(online_asset_exists)
        elif availability == "offline":
            query = query.where(~online_asset_exists)
        total = session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
        query = query.order_by(Generation.created_at, Generation.id).offset((page - 1) * page_size).limit(page_size)
        rows = session.scalars(query).all()
        generation_ids = [generation.id for generation in rows]
        playlist_values: dict[str, list[tuple[str, str]]] = {generation_id: [] for generation_id in generation_ids}
        type_values, seeded_type_values = _effective_type_values(session, generation_ids)
        direct_styles, inherited_styles, effective_styles = _effective_style_values(session, generation_ids)
        if generation_ids:
            source_rows = session.execute(
                select(Asset.generation_id, SourcePlaylist.id, SourcePlaylist.original_name)
                .join(PlaylistAssetMembership, PlaylistAssetMembership.asset_id == Asset.id)
                .join(SourcePlaylist, SourcePlaylist.id == PlaylistAssetMembership.source_playlist_id)
                .where(Asset.generation_id.in_(generation_ids))
                .distinct()
                .order_by(SourcePlaylist.original_name)
            ).all()
            for generation_id, source_id, source_name in source_rows:
                playlist_values[generation_id].append((source_id, source_name))
        items = [
            {
                "id": generation.id,
                "suno_uuid": generation.suno_uuid,
                "title": generation.title,
                "personal_rating": generation.personal_rating,
                "annotation_revision": generation.annotation_revision,
                "background_to_stunner": generation.background_to_stunner,
                "suno_version": generation.suno_version,
                "version_source": generation.version_source,
                "version_confidence": generation.version_confidence,
                "version_explanation": generation.version_explanation,
                "notes": generation.notes,
                "asset_count": len(generation.assets),
                "available": any(asset.available for asset in generation.assets),
                "availability": "online" if any(asset.available for asset in generation.assets) else "offline",
                "duration_ms": next(
                    (asset.duration_ms for asset in generation.assets if asset.available and asset.duration_ms is not None),
                    next((asset.duration_ms for asset in generation.assets if asset.duration_ms is not None), None),
                ),
                "types": type_values[generation.id],
                "seeded_types": seeded_type_values[generation.id],
                "styles": direct_styles[generation.id],
                "direct_styles": direct_styles[generation.id],
                "inherited_styles": inherited_styles[generation.id],
                "effective_styles": effective_styles[generation.id],
                "source_playlist_ids": [source_id for source_id, _name in playlist_values[generation.id]],
                "source_playlist_names": [name for _source_id, name in playlist_values[generation.id]],
            }
            for generation in rows
        ]
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": (total + page_size - 1) // page_size,
        }

    @app.get("/api/generations/{generation_id}")
    def get_generation(generation_id: str, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        generation = session.get(Generation, generation_id)
        if not generation:
            raise HTTPException(status_code=404, detail="generation not found")
        return _serialize_generation_detail(session, generation)

    @app.patch("/api/generations/{generation_id}")
    def patch_generation_annotation(
        generation_id: str,
        payload: GenerationAnnotationPatch,
        session: Session = Depends(session_dependency),
        *,
        _event_action: str = "edit",
        _undone_revision: int | None = None,
        _commit: bool = True,
    ) -> dict[str, Any]:
        generation = session.get(Generation, generation_id)
        if not generation:
            raise HTTPException(status_code=404, detail="generation not found")

        before = _annotation_state(session, generation)
        next_rating = payload.personal_rating if "personal_rating" in payload.model_fields_set else generation.personal_rating
        next_types = sorted(payload.types) if "types" in payload.model_fields_set and payload.types is not None else before["types"]
        next_background = payload.background_to_stunner if "background_to_stunner" in payload.model_fields_set else generation.background_to_stunner
        version_requested = "suno_version" in payload.model_fields_set
        if version_requested:
            next_version = payload.suno_version
            next_version_source = "manual" if next_version else None
            next_version_confidence = "authoritative" if next_version else None
            next_version_explanation = "Set manually in Sirena" if next_version else None
        else:
            next_version = generation.suno_version
            next_version_source = generation.version_source
            next_version_confidence = generation.version_confidence
            next_version_explanation = generation.version_explanation
        next_notes = (payload.notes.strip() or None) if "notes" in payload.model_fields_set and payload.notes is not None else (None if "notes" in payload.model_fields_set else generation.notes)
        next_tags = {
            "styles": _normalize_tag_values(payload.styles) if "styles" in payload.model_fields_set and payload.styles is not None else before["styles"],
            "moods": _normalize_tag_values(payload.moods) if "moods" in payload.model_fields_set and payload.moods is not None else before["moods"],
            "issues": _normalize_tag_values(payload.issues) if "issues" in payload.model_fields_set and payload.issues is not None else before["issues"],
        }
        requested_primary = (
            _normalize_tag_value(payload.primary_style) if payload.primary_style is not None else None
        ) if "primary_style" in payload.model_fields_set else before["primary_style"]
        next_primary = next(
            (item for item in next_tags["styles"] if requested_primary and item.casefold() == requested_primary.casefold()),
            None,
        )
        if requested_primary and next_primary is None:
            raise HTTPException(status_code=422, detail="primary_style must be one of styles")
        existing_overrides = {
            item.type_value: item
            for item in session.scalars(
                select(GenerationTypeOverride).where(GenerationTypeOverride.generation_id == generation_id)
            ).all()
        }
        after = {
            "personal_rating": next_rating, "types": next_types, "background_to_stunner": next_background,
            "suno_version": next_version, "version_source": next_version_source,
            "version_confidence": next_version_confidence, "version_explanation": next_version_explanation,
            "notes": next_notes, **next_tags, "primary_style": next_primary,
        }
        changed = after != before

        # The revision predicate is the transaction's compare-and-swap gate.  The
        # annotation writes below occur only after it has claimed the next revision.
        if changed:
            changes: dict[Any, Any] = {"annotation_revision": Generation.annotation_revision + 1}
            if "personal_rating" in payload.model_fields_set:
                changes["personal_rating"] = next_rating
            if "background_to_stunner" in payload.model_fields_set:
                changes["background_to_stunner"] = next_background
            if version_requested:
                changes.update(
                    suno_version=next_version,
                    version_source=next_version_source,
                    version_confidence=next_version_confidence,
                    version_explanation=next_version_explanation,
                )
            if "notes" in payload.model_fields_set:
                changes["notes"] = next_notes
            claimed = session.execute(
                update(Generation)
                .where(Generation.id == generation_id, Generation.annotation_revision == payload.expected_revision)
                .values(changes)
            )
        else:
            # Even a semantic no-op must verify the caller's snapshot is current.
            # Supplying the column itself suppresses SQLAlchemy's on-update timestamp.
            claimed = session.execute(
                update(Generation)
                .where(Generation.id == generation_id, Generation.annotation_revision == payload.expected_revision)
                .values(annotation_revision=Generation.annotation_revision, updated_at=Generation.updated_at)
            )
        if claimed.rowcount != 1:
            if _commit:
                session.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="annotation revision is stale")

        if not changed:
            if _commit:
                session.commit()
            else:
                session.flush()
            session.refresh(generation)
            return _serialize_generation_detail(session, generation)

        if "types" in payload.model_fields_set:
            desired_types = set(next_types)
            for type_value in range(6):
                override = existing_overrides.get(type_value)
                if override:
                    override.included = type_value in desired_types
                else:
                    session.add(
                        GenerationTypeOverride(
                            generation_id=generation_id,
                            type_value=type_value,
                            included=type_value in desired_types,
                        )
                    )

        if any(field in payload.model_fields_set for field in {"styles", "primary_style", "moods", "issues"}):
            session.execute(delete(GenerationUserTag).where(GenerationUserTag.generation_id == generation_id))
            for kind, values in (("style", next_tags["styles"]), ("mood", next_tags["moods"]), ("issue", next_tags["issues"])):
                for value in values:
                    session.add(GenerationUserTag(
                        generation_id=generation_id,
                        kind=kind,
                        value=value,
                        is_primary=kind == "style" and value.casefold() == (next_primary or "").casefold(),
                    ))

        session.add(
            AnnotationEvent(
                generation_id=generation_id,
                revision=payload.expected_revision + 1,
                before_state=before,
                after_state=after,
                action=_event_action,
                undone_revision=_undone_revision,
            )
        )
        if _commit:
            session.commit()
        else:
            session.flush()
        session.refresh(generation)
        return _serialize_generation_detail(session, generation)

    @app.get("/api/generations/{generation_id}/annotation-history")
    def generation_annotation_history(generation_id: str, session: Session = Depends(session_dependency)) -> list[dict[str, Any]]:
        if not session.get(Generation, generation_id):
            raise HTTPException(status_code=404, detail="generation not found")
        events = session.scalars(
            select(AnnotationEvent)
            .where(AnnotationEvent.generation_id == generation_id)
            .order_by(AnnotationEvent.revision)
        ).all()
        return [
            {
                "id": event.id,
                "revision": event.revision,
                "before": event.before_state,
                "after": event.after_state,
                "action": event.action,
                "undone_revision": event.undone_revision,
                "summary": _history_summary(event.before_state, event.after_state, event.action),
                "created_at": event.created_at,
            }
            for event in events
        ]

    @app.post("/api/generations/{generation_id}/annotation-history/undo")
    def undo_latest_annotation(
        generation_id: str,
        payload: AnnotationUndoRequest,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        """Restore the last event's before-state as one new audit event."""
        if not session.get(Generation, generation_id):
            raise HTTPException(status_code=404, detail="generation not found")
        latest = session.scalar(
            select(AnnotationEvent)
            .where(AnnotationEvent.generation_id == generation_id)
            .order_by(AnnotationEvent.revision.desc())
            .limit(1)
        )
        if latest is None:
            raise HTTPException(status_code=404, detail="no annotation event to undo")
        target = latest.before_state
        result = patch_generation_annotation(
            generation_id,
            GenerationAnnotationPatch(
                expected_revision=payload.expected_revision,
                personal_rating=target.get("personal_rating"),
                types=target.get("types", []),
                background_to_stunner=target.get("background_to_stunner"),
                suno_version=target.get("suno_version"),
                notes=target.get("notes"),
                styles=target.get("styles", []),
                primary_style=target.get("primary_style"),
                moods=target.get("moods", []),
                issues=target.get("issues", []),
            ),
            session,
            _event_action="undo",
            _undone_revision=latest.revision,
        )
        return result

    def _serialize_organize_batch(session: Session, batch: OrganizeBatch) -> dict[str, Any]:
        items = session.scalars(
            select(OrganizeBatchItem)
            .where(OrganizeBatchItem.organize_batch_id == batch.id)
            .order_by(OrganizeBatchItem.position)
        ).all()
        generations = {
            generation.id: generation
            for generation in session.scalars(
                select(Generation).options(selectinload(Generation.assets)).where(Generation.id.in_([item.generation_id for item in items]))
            ).all()
        } if items else {}
        return {
            "id": batch.id,
            "mode": batch.mode,
            "size": batch.requested_size,
            "filters": batch.filters,
            "status": batch.status,
            "created_at": batch.created_at,
            "completed_at": batch.completed_at,
            "items": [
                {"position": item.position, "state": item.state, "generation": _serialize_generation_detail(session, generations[item.generation_id])}
                for item in items
            ],
        }

    def _matches_organize_filters(session: Session, generation: Generation, filters: OrganizeFilters | None) -> bool:
        if filters is None:
            return True
        if filters.personal_ratings is not None and generation.personal_rating not in filters.personal_ratings:
            return False
        if filters.background_to_stunner is not None and generation.background_to_stunner not in filters.background_to_stunner:
            return False
        types, _ = _effective_type_values(session, [generation.id])
        if filters.types is not None and not set(types[generation.id]).intersection(filters.types):
            return False
        if filters.has_notes is not None and bool(generation.notes and generation.notes.strip()) != filters.has_notes:
            return False
        if filters.tags is not None and filters.tag_kind is not None:
            actual = _tag_state(session, generation.id)[f"{filters.tag_kind}s"]
            if not set(value.casefold() for value in actual).intersection(value.casefold() for value in filters.tags):
                return False
        return True

    def _organize_sort_key(session: Session, generation: Generation, mode: str) -> tuple[Any, ...]:
        state = _annotation_state(session, generation)
        filled = sum(value is not None and value != [] for key, value in state.items() if key != "notes") + bool(state["notes"])
        last_batched = session.scalar(
            select(func.max(OrganizeBatchItem.created_at)).where(OrganizeBatchItem.generation_id == generation.id)
        )
        last_completed = session.scalar(
            select(func.max(OrganizeBatchItem.updated_at)).where(
                OrganizeBatchItem.generation_id == generation.id,
                OrganizeBatchItem.state == "completed",
            )
        )
        last_batched_key = last_batched.isoformat() if last_batched else ""
        last_completed_key = last_completed.isoformat() if last_completed else ""
        if mode == "discovery":
            return (filled, last_batched_key, generation.created_at, generation.id)
        if mode == "cleanup":
            return (filled, last_batched_key, generation.created_at, generation.id)
        if mode == "rediscovery":
            return (last_completed_key, last_batched_key, generation.created_at, generation.id)
        if mode == "balanced":
            return (
                state["personal_rating"] is not None,
                bool(state["types"]),
                filled,
                last_batched_key,
                generation.created_at,
                generation.id,
            )
        return (last_batched_key, generation.id)

    @app.post("/api/organize/batches", status_code=status.HTTP_201_CREATED)
    def create_organize_batch(payload: OrganizeBatchCreate, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        # The EXISTS gate means a batch is always playable by default, without
        # probing or changing a source file.
        online = exists(select(Asset.id).where(Asset.generation_id == Generation.id, Asset.available.is_(True)))
        candidates = session.scalars(select(Generation).options(selectinload(Generation.assets)).where(online)).all()
        candidates = [item for item in candidates if _matches_organize_filters(session, item, payload.filters)]
        candidates.sort(key=lambda item: _organize_sort_key(session, item, payload.mode))
        batch = OrganizeBatch(mode=payload.mode, requested_size=payload.size, filters=payload.filters.model_dump(mode="json") if payload.filters else None)
        session.add(batch)
        session.flush()
        for position, generation in enumerate(candidates[:payload.size]):
            session.add(OrganizeBatchItem(organize_batch_id=batch.id, generation_id=generation.id, position=position))
        session.commit()
        return _serialize_organize_batch(session, batch)

    @app.get("/api/daily-10")
    def get_daily_ten(
        local_date: str = Query(alias="date"), session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        """Get the stable review batch for a client-selected local calendar day."""
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", local_date):
            raise HTTPException(status_code=422, detail="date must use YYYY-MM-DD")
        try:
            calendar_date.fromisoformat(local_date)
        except ValueError as error:
            raise HTTPException(status_code=422, detail="date must be a valid calendar date") from error

        # A deterministic ID persists the selection across refreshes and
        # devices without altering normal, user-created Organize batches.
        daily_id = str(uuid5(NAMESPACE_URL, f"sirena:daily-10:{local_date}"))
        existing = session.get(OrganizeBatch, daily_id)
        if existing:
            return _serialize_organize_batch(session, existing)

        online = exists(select(Asset.id).where(Asset.generation_id == Generation.id, Asset.available.is_(True)))
        candidates = session.scalars(select(Generation).options(selectinload(Generation.assets)).where(online)).all()
        candidates.sort(key=lambda item: _organize_sort_key(session, item, "balanced"))
        if len(candidates) < 10:
            raise HTTPException(status_code=409, detail="Daily 10 needs at least 10 available catalog tracks")

        # The nested transaction makes a simultaneous request harmless: only
        # one can insert this deterministic id, and the other returns it.
        try:
            with session.begin_nested():
                batch = OrganizeBatch(
                    id=daily_id,
                    mode="balanced",
                    requested_size=10,
                    filters={"daily_date": local_date},
                )
                session.add(batch)
                session.flush()
                for position, generation in enumerate(candidates[:10]):
                    session.add(OrganizeBatchItem(organize_batch_id=batch.id, generation_id=generation.id, position=position))
                session.flush()
        except IntegrityError:
            # A unique-key collision can only be a concurrent creation of this
            # daily batch.  Query the winner; re-raise anything else.
            winner = session.get(OrganizeBatch, daily_id)
            if not winner:
                raise
            return _serialize_organize_batch(session, winner)
        session.commit()
        return _serialize_organize_batch(session, batch)

    def _explore_match(
        generation: Generation,
        filters: ExploreFilters | None,
        *,
        styles: dict[str, list[str]],
        types: dict[str, list[int]],
        source_playlist_ids: dict[str, set[str]],
        collection_ids: dict[str, set[str]],
        source_playlist_name: str | None,
        collection_name: str | None,
    ) -> tuple[bool, list[str]]:
        """Apply every requested Explore filter and explain each satisfied one."""
        if filters is None or not filters.model_fields_set:
            return True, []
        reasons: list[str] = []
        if filters.styles is not None:
            requested = {style.casefold(): style for style in filters.styles}
            matched_style = next((style for style in styles[generation.id] if style.casefold() in requested), None)
            if matched_style is None:
                return False, []
            reasons.append(f"Style: {matched_style}")
        if filters.personal_rating_floor is not None:
            if generation.personal_rating is None or generation.personal_rating < filters.personal_rating_floor:
                return False, []
            reasons.append(f"Rating {generation.personal_rating} meets floor {filters.personal_rating_floor}")
        if filters.background_to_stunner is not None:
            spectrum = filters.background_to_stunner
            if generation.background_to_stunner is None or not spectrum.min <= generation.background_to_stunner <= spectrum.max:
                return False, []
            reasons.append(
                f"Background-to-Stunner {generation.background_to_stunner} is within {spectrum.min}\u2013{spectrum.max}"
            )
        if filters.types is not None:
            matched_type = next((value for value in types[generation.id] if value in filters.types), None)
            if matched_type is None:
                return False, []
            reasons.append(f"Type {matched_type}")
        if filters.source_playlist_id is not None:
            if filters.source_playlist_id not in source_playlist_ids[generation.id]:
                return False, []
            reasons.append(f"Source playlist: {source_playlist_name}")
        if filters.collection_id is not None:
            if filters.collection_id not in collection_ids[generation.id]:
                return False, []
            reasons.append(f"Collection: {collection_name}")
        return True, reasons

    @app.post("/api/explore/queues")
    def create_explore_queue(payload: ExploreQueueCreate, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        """Create an in-memory deterministic listening queue from catalog reads.

        This intentionally performs no writes: a caller can replay the same
        request against the same current catalog, while a later save-as-
        collection action remains a separate, explicit mutation.
        """
        filters = payload.filters
        source_playlist = None
        collection = None
        if filters and filters.source_playlist_id:
            source_playlist = session.get(SourcePlaylist, filters.source_playlist_id)
            if source_playlist is None:
                raise HTTPException(status_code=404, detail="source playlist not found")
        if filters and filters.collection_id:
            collection = session.get(Collection, filters.collection_id)
            if collection is None:
                raise HTTPException(status_code=404, detail="collection not found")

        # EXISTS avoids duplicate candidates when one generation has multiple
        # online files or source-playlist memberships.  A generation appears at
        # most once in the temporary queue.
        online = exists(select(Asset.id).where(Asset.generation_id == Generation.id, Asset.available.is_(True)))
        candidates = session.scalars(
            select(Generation).options(selectinload(Generation.assets)).where(online).order_by(Generation.id)
        ).all()
        generation_ids = [generation.id for generation in candidates]
        source_playlist_ids: dict[str, set[str]] = {generation_id: set() for generation_id in generation_ids}
        collection_ids: dict[str, set[str]] = {generation_id: set() for generation_id in generation_ids}
        types, _seeded_types = _effective_type_values(session, generation_ids)
        _direct_styles, _inherited_styles, effective_styles = _effective_style_values(session, generation_ids)
        if generation_ids:
            for generation_id, playlist_id in session.execute(
                select(Asset.generation_id, PlaylistAssetMembership.source_playlist_id)
                .join(PlaylistAssetMembership, PlaylistAssetMembership.asset_id == Asset.id)
                .where(Asset.generation_id.in_(generation_ids))
                .distinct()
            ):
                source_playlist_ids[generation_id].add(playlist_id)
            for generation_id, collection_id in session.execute(
                select(CollectionGenerationMembership.generation_id, CollectionGenerationMembership.collection_id)
                .where(CollectionGenerationMembership.generation_id.in_(generation_ids))
            ):
                collection_ids[generation_id].add(collection_id)

        matches: list[tuple[Generation, list[str]]] = []
        for generation in candidates:
            matched, reasons = _explore_match(
                generation,
                filters,
                styles=effective_styles,
                types=types,
                source_playlist_ids=source_playlist_ids,
                collection_ids=collection_ids,
                source_playlist_name=source_playlist.original_name if source_playlist else None,
                collection_name=collection.name if collection else None,
            )
            if matched:
                matches.append((generation, reasons))

        # SHA-256, rather than Python's process-randomized hash or incidental
        # database order, makes the ordering reproducible from the explicit
        # seed and immutable generation identity.
        matches.sort(key=lambda item: (sha256(f"{payload.seed}\0{item[0].id}".encode("utf-8")).hexdigest(), item[0].id))
        selected = matches[:payload.size]
        filters_document = filters.model_dump(mode="json", exclude_none=True) if filters else None
        is_any_music = filters is None or not filters.model_fields_set
        empty_reason = None
        if not selected:
            empty_reason = (
                "No online generations are cataloged."
                if not candidates
                else ("No online generations match the requested filters." if not is_any_music else "No online generations are cataloged.")
            )
        return {
            "seed": payload.seed,
            "size": payload.size,
            "filters": filters_document,
            "is_any_music": is_any_music,
            "online_candidate_count": len(candidates),
            "matched_count": len(matches),
            "empty_reason": empty_reason,
            "items": [
                {
                    "position": position,
                    # The score counts requested hard filters satisfied, not an
                    # AI confidence estimate.  Any music therefore scores 0.
                    "match_score": len(reasons),
                    "match_reasons": reasons if reasons else ["Any music: available online"],
                    "generation": _serialize_generation_detail(session, generation),
                }
                for position, (generation, reasons) in enumerate(selected)
            ],
        }

    @app.get("/api/organize/batches/{batch_id}")
    def get_organize_batch(batch_id: str, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        batch = session.get(OrganizeBatch, batch_id)
        if not batch:
            raise HTTPException(status_code=404, detail="organize batch not found")
        return _serialize_organize_batch(session, batch)

    @app.patch("/api/organize/batches/{batch_id}/items/{generation_id}")
    def update_organize_batch_item(
        batch_id: str,
        generation_id: str,
        payload: OrganizeBatchItemPatch,
        session: Session = Depends(session_dependency),
        *,
        _commit: bool = True,
    ) -> dict[str, Any]:
        batch = session.get(OrganizeBatch, batch_id)
        if not batch:
            raise HTTPException(status_code=404, detail="organize batch not found")
        item = session.scalar(select(OrganizeBatchItem).where(
            OrganizeBatchItem.organize_batch_id == batch_id,
            OrganizeBatchItem.generation_id == generation_id,
        ))
        if not item:
            raise HTTPException(status_code=404, detail="organize batch item not found")
        item.state = payload.state
        items = session.scalars(select(OrganizeBatchItem).where(OrganizeBatchItem.organize_batch_id == batch_id)).all()
        if items and all(current.state != "pending" for current in items):
            batch.status, batch.completed_at = "completed", datetime.now(timezone.utc)
        elif batch.status == "completed":
            batch.status, batch.completed_at = "active", None
        if _commit:
            session.commit()
        else:
            session.flush()
        return _serialize_organize_batch(session, batch)

    @app.get("/api/generations/{generation_id}/stream")
    def stream_generation(
        generation_id: str,
        request: Request,
        session: Session = Depends(session_dependency),
    ) -> StreamingResponse:
        generation = session.get(Generation, generation_id)
        if not generation:
            raise HTTPException(status_code=404, detail="generation not found")
        path = None
        current = None
        for asset in (item for item in generation.assets if item.available):
            root = session.get(LibraryRoot, asset.library_root_id)
            if not root:
                continue
            try:
                candidate = safe_asset_path(root, asset.relative_path)
                candidate_stat = candidate.stat()
            except (ValueError, OSError):
                continue
            path, current = candidate, candidate_stat
            break
        if path is None or current is None:
            raise HTTPException(status_code=404, detail="no available source file")
        byte_range = _range_or_416(request.headers.get("range"), current.st_size)
        start, end = byte_range if byte_range else (0, current.st_size - 1)
        length = end - start + 1
        headers = {"Accept-Ranges": "bytes", "Content-Length": str(length)}
        if byte_range:
            headers["Content-Range"] = f"bytes {start}-{end}/{current.st_size}"
        return StreamingResponse(
            _stream_file_range(path, start, length),
            status_code=206 if byte_range else 200,
            headers=headers,
            media_type="audio/wav",
        )

    def create_companion_explore_preview(
        seed: str,
        size: int,
        filters: dict[str, Any] | None,
        session: Session,
    ) -> dict[str, Any]:
        """Adapt the companion's safe filter subset to the existing Explore service."""
        request = ExploreQueueCreate(
            seed=seed,
            size=size,
            filters=ExploreFilters.model_validate(filters) if filters else None,
        )
        return create_explore_queue(request, session)

    app.include_router(
        build_companion_router(
            session_dependency=session_dependency,
            serialize_track=lambda session, generation: redact_generation(_serialize_generation_detail(session, generation)),
            create_explore_preview=create_companion_explore_preview,
        )
    )

    frontend_dist = PROJECT_DIR / "frontend" / "dist"
    if frontend_dist.is_dir():
        app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")

    return app


app = create_app()
