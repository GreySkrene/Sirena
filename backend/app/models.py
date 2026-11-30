from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def new_id() -> str:
    return str(uuid.uuid4())


class Timestamped:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class LibraryRoot(Timestamped, Base):
    __tablename__ = "library_roots"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    path: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    assets: Mapped[list["Asset"]] = relationship(back_populates="library_root")
    scan_runs: Mapped[list["ScanRun"]] = relationship(back_populates="library_root")


class ScanRun(Base):
    __tablename__ = "scan_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    library_root_id: Mapped[str] = mapped_column(ForeignKey("library_roots.id", ondelete="RESTRICT"), nullable=False)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)  # sample | full
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="running")
    selector_seed: Mapped[str | None] = mapped_column(String(255))
    sample_limit: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    report: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)

    library_root: Mapped[LibraryRoot] = relationship(back_populates="scan_runs")


class SourcePlaylist(Timestamped, Base):
    """Immutable imported source identity; display organization belongs in collections later."""

    __tablename__ = "source_playlists"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    library_root_id: Mapped[str] = mapped_column(ForeignKey("library_roots.id", ondelete="RESTRICT"), nullable=False)
    original_name: Mapped[str] = mapped_column(String(512), nullable=False)
    original_url: Mapped[str | None] = mapped_column(Text)
    local_folder: Mapped[str] = mapped_column(Text, nullable=False)
    import_source: Mapped[str] = mapped_column(String(64), nullable=False, default="filesystem")
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    is_type_seed: Mapped[int | None] = mapped_column(Integer)
    # This revision belongs only to locally assigned playlist styles. Scanner
    # observations intentionally do not alter it.
    style_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))

    __table_args__ = (UniqueConstraint("library_root_id", "local_folder", name="uq_playlist_root_folder"),)
    observations: Mapped[list["SourcePlaylistObservation"]] = relationship(back_populates="source_playlist")
    style_assignments: Mapped[list["SourcePlaylistStyle"]] = relationship(back_populates="source_playlist")


class SourcePlaylistStyle(Timestamped, Base):
    """A locally assigned style and its source-playlist provenance.

    This is deliberately separate from ``GenerationUserTag``: a style assigned
    to a source playlist is inherited catalog evidence, never a direct,
    user-owned generation annotation.
    """

    __tablename__ = "source_playlist_styles"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source_playlist_id: Mapped[str] = mapped_column(ForeignKey("source_playlists.id", ondelete="CASCADE"), nullable=False)
    value: Mapped[str] = mapped_column(String(128), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="manual")
    provenance: Mapped[str | None] = mapped_column(Text)

    source_playlist: Mapped[SourcePlaylist] = relationship(back_populates="style_assignments")
    __table_args__ = (
        UniqueConstraint("source_playlist_id", "value", name="uq_source_playlist_style"),
    )


class SourcePlaylistObservation(Base):
    __tablename__ = "source_playlist_observations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source_playlist_id: Mapped[str] = mapped_column(ForeignKey("source_playlists.id", ondelete="CASCADE"), nullable=False)
    scan_run_id: Mapped[str] = mapped_column(ForeignKey("scan_runs.id", ondelete="RESTRICT"), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    member_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    source_playlist: Mapped[SourcePlaylist] = relationship(back_populates="observations")
    __table_args__ = (UniqueConstraint("source_playlist_id", "scan_run_id", name="uq_playlist_observation_run"),)


class Generation(Timestamped, Base):
    __tablename__ = "generations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    suno_uuid: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    title: Mapped[str | None] = mapped_column(String(1024))
    personal_rating: Mapped[int | None] = mapped_column(Integer)  # intentionally distinct from types
    # Incremented only for user-owned rating/type annotation changes.  Scanner
    # imports deliberately do not participate in this optimistic-concurrency value.
    annotation_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    background_to_stunner: Mapped[int | None] = mapped_column(Integer)
    suno_version: Mapped[str | None] = mapped_column(String(32))
    version_source: Mapped[str | None] = mapped_column(String(32))
    version_confidence: Mapped[str | None] = mapped_column(String(32))
    version_explanation: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)

    assets: Mapped[list["Asset"]] = relationship(back_populates="generation")


class Asset(Timestamped, Base):
    __tablename__ = "assets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    library_root_id: Mapped[str] = mapped_column(ForeignKey("library_roots.id", ondelete="RESTRICT"), nullable=False)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id", ondelete="RESTRICT"), nullable=False)
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    mtime_ns: Mapped[int] = mapped_column(Integer, nullable=False)
    format: Mapped[str] = mapped_column(String(32), nullable=False, default="wav")
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    sample_rate: Mapped[int | None] = mapped_column(Integer)
    channels: Mapped[int | None] = mapped_column(Integer)
    bits_per_sample: Mapped[int | None] = mapped_column(Integer)
    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_seen_scan_id: Mapped[str | None] = mapped_column(ForeignKey("scan_runs.id", ondelete="SET NULL"))

    library_root: Mapped[LibraryRoot] = relationship(back_populates="assets")
    generation: Mapped[Generation] = relationship(back_populates="assets")
    __table_args__ = (UniqueConstraint("library_root_id", "relative_path", name="uq_asset_root_path"),)


class PlaylistAssetMembership(Base):
    __tablename__ = "playlist_asset_memberships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    source_playlist_id: Mapped[str] = mapped_column(ForeignKey("source_playlists.id", ondelete="RESTRICT"), nullable=False)
    asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"), nullable=False)
    first_observed_scan_id: Mapped[str] = mapped_column(ForeignKey("scan_runs.id", ondelete="RESTRICT"), nullable=False)
    last_observed_scan_id: Mapped[str] = mapped_column(ForeignKey("scan_runs.id", ondelete="RESTRICT"), nullable=False)
    source_order: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (UniqueConstraint("source_playlist_id", "asset_id", name="uq_playlist_asset"),)


class MetadataEvidence(Base):
    __tablename__ = "metadata_evidence"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    generation_id: Mapped[str | None] = mapped_column(ForeignKey("generations.id", ondelete="CASCADE"))
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="CASCADE"))
    field_name: Mapped[str] = mapped_column(String(128), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence: Mapped[str] = mapped_column(String(32), nullable=False, default="observed")
    scan_run_id: Mapped[str | None] = mapped_column(ForeignKey("scan_runs.id", ondelete="SET NULL"))


class GenerationLink(Base):
    __tablename__ = "generation_links"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id", ondelete="CASCADE"), nullable=False)
    related_generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id", ondelete="CASCADE"), nullable=False)
    relation: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="manual")
    confidence: Mapped[str] = mapped_column(String(32), nullable=False, default="confirmed")
    __table_args__ = (UniqueConstraint("generation_id", "related_generation_id", "relation", name="uq_generation_link"),)


class GenerationType(Base):
    __tablename__ = "generation_types"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id", ondelete="CASCADE"), nullable=False)
    type_value: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    source_playlist_id: Mapped[str | None] = mapped_column(ForeignKey("source_playlists.id", ondelete="RESTRICT"))
    provenance: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("generation_id", "type_value", "source", "source_playlist_id", name="uq_generation_type_provenance"),)


class GenerationTypeOverride(Timestamped, Base):
    """User-owned effective type choice, layered over immutable imported evidence."""

    __tablename__ = "generation_type_overrides"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id", ondelete="CASCADE"), nullable=False)
    type_value: Mapped[int] = mapped_column(Integer, nullable=False)
    included: Mapped[bool] = mapped_column(Boolean, nullable=False)

    __table_args__ = (
        CheckConstraint("type_value >= 0 AND type_value <= 5", name="ck_generation_type_override_value"),
        UniqueConstraint("generation_id", "type_value", name="uq_generation_type_override"),
    )


class AnnotationEvent(Base):
    """Append-only local audit of a completed annotation revision."""

    __tablename__ = "annotation_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id", ondelete="CASCADE"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    before_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    after_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    # ``undo`` is an ordinary later event; prior audit facts are never edited.
    action: Mapped[str] = mapped_column(String(16), nullable=False, default="edit", server_default=text("'edit'"))
    undone_revision: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (UniqueConstraint("generation_id", "revision", name="uq_annotation_event_generation_revision"),)


class GenerationUserTag(Timestamped, Base):
    """User classifications only; imported metadata remains evidence elsewhere."""

    __tablename__ = "generation_user_tags"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[str] = mapped_column(String(128), nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (
        CheckConstraint("kind IN ('style', 'mood', 'issue')", name="ck_generation_user_tag_kind"),
        UniqueConstraint("generation_id", "kind", "value", name="uq_generation_user_tag"),
    )


class OrganizeBatch(Base):
    """A persisted, stable set of review candidates; it never changes media."""

    __tablename__ = "organize_batches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    requested_size: Mapped[int] = mapped_column(Integer, nullable=False)
    filters: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("mode IN ('discovery', 'cleanup', 'rediscovery', 'balanced', 'focused')", name="ck_organize_batch_mode"),
        CheckConstraint("requested_size >= 5 AND requested_size <= 15", name="ck_organize_batch_size"),
        CheckConstraint("status IN ('active', 'completed')", name="ck_organize_batch_status"),
    )


class OrganizeBatchItem(Timestamped, Base):
    __tablename__ = "organize_batch_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    organize_batch_id: Mapped[str] = mapped_column(ForeignKey("organize_batches.id", ondelete="CASCADE"), nullable=False)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id", ondelete="RESTRICT"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")

    __table_args__ = (
        CheckConstraint("position >= 0", name="ck_organize_batch_item_position"),
        CheckConstraint("state IN ('pending', 'completed', 'skipped')", name="ck_organize_batch_item_state"),
        UniqueConstraint("organize_batch_id", "generation_id", name="uq_organize_batch_generation"),
        UniqueConstraint("organize_batch_id", "position", name="uq_organize_batch_position"),
    )


class Collection(Timestamped, Base):
    """A user-owned, logical grouping.  It never represents a media folder."""

    __tablename__ = "collections"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    purpose: Mapped[str | None] = mapped_column(Text)
    parent_collection_id: Mapped[str | None] = mapped_column(ForeignKey("collections.id", ondelete="SET NULL"))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))

    __table_args__ = (Index("ix_collections_parent", "parent_collection_id"),)


class CollectionAlias(Timestamped, Base):
    __tablename__ = "collection_aliases"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    collection_id: Mapped[str] = mapped_column(ForeignKey("collections.id", ondelete="CASCADE"), nullable=False)
    alias: Mapped[str] = mapped_column(String(255), nullable=False)

    __table_args__ = (UniqueConstraint("collection_id", "alias", name="uq_collection_alias"),)


class CollectionGenerationMembership(Timestamped, Base):
    __tablename__ = "collection_generation_memberships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    collection_id: Mapped[str] = mapped_column(ForeignKey("collections.id", ondelete="CASCADE"), nullable=False)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id", ondelete="RESTRICT"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        CheckConstraint("position >= 0", name="ck_collection_membership_position"),
        UniqueConstraint("collection_id", "generation_id", name="uq_collection_generation"),
        UniqueConstraint("collection_id", "position", name="uq_collection_generation_position"),
    )


class CollectionLineage(Base):
    """Directed, user-declared collection history; it does not change membership."""

    __tablename__ = "collection_lineage"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    collection_id: Mapped[str] = mapped_column(ForeignKey("collections.id", ondelete="CASCADE"), nullable=False)
    related_collection_id: Mapped[str] = mapped_column(ForeignKey("collections.id", ondelete="RESTRICT"), nullable=False)
    relation: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("relation IN ('derived_from', 'merged_into', 'replaced_by')", name="ck_collection_lineage_relation"),
        UniqueConstraint("collection_id", "related_collection_id", "relation", name="uq_collection_lineage"),
    )


class CollectionEvent(Base):
    """Append-only snapshots make collection work auditable and reversible."""

    __tablename__ = "collection_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    collection_id: Mapped[str] = mapped_column(ForeignKey("collections.id", ondelete="CASCADE"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    before_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    after_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (UniqueConstraint("collection_id", "revision", name="uq_collection_event_revision"),)


class Anomaly(Base):
    __tablename__ = "anomalies"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    scan_run_id: Mapped[str | None] = mapped_column(ForeignKey("scan_runs.id", ondelete="SET NULL"))
    asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(128), nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class BackgroundJob(Timestamped, Base):
    __tablename__ = "background_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)


class TelegramPairingCode(Base):
    """One-time pairing secret stored only as a digest, never as the code."""

    __tablename__ = "telegram_pairing_codes"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    code_digest: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TelegramChatPairing(Base):
    """Local allowlist state for one Telegram private chat.

    Telegram identities are retained only after a locally generated, one-time
    code is presented.  A pending request cannot receive catalog information.
    """

    __tablename__ = "telegram_chat_pairings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_update_id: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'revoked')", name="ck_telegram_chat_pairing_status"),
        Index("ix_telegram_chat_pairings_status", "status"),
    )


class TelegramUpdateReceipt(Base):
    """Idempotency receipt for updates successfully handled by long polling."""

    __tablename__ = "telegram_update_receipts"
    update_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    disposition: Mapped[str] = mapped_column(String(32), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TelegramWorkerState(Base):
    """One redacted operational record for the local long-poll worker."""

    __tablename__ = "telegram_worker_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="stopped")
    last_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Deliberately generic/reviewed text: never a request URL or token.
    last_error: Mapped[str | None] = mapped_column(String(256))
    last_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_telegram_worker_state_singleton"),
        CheckConstraint("state IN ('stopped', 'starting', 'running', 'stopping', 'error')", name="ck_telegram_worker_state_status"),
    )


class TelegramDailyCard(Base):
    """One sent Daily 10 card and its identity-bound interaction context."""

    __tablename__ = "telegram_daily_cards"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    pairing_id: Mapped[str] = mapped_column(ForeignKey("telegram_chat_pairings.id", ondelete="CASCADE"), nullable=False)
    organize_batch_id: Mapped[str] = mapped_column(ForeignKey("organize_batches.id", ondelete="RESTRICT"), nullable=False)
    daily_date: Mapped[str] = mapped_column(String(10), nullable=False)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id", ondelete="RESTRICT"), nullable=False)
    expected_annotation_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    telegram_message_id: Mapped[int | None] = mapped_column(Integer)
    # Telegram text messages use ``editMessageText`` while audio cards use
    # ``editMessageCaption``. Keeping this durable avoids guessing from a
    # message ID when a callback is received after a restart.
    telegram_message_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="text", server_default=text("'text'"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    note_pending_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("pairing_id", "organize_batch_id", "generation_id", name="uq_telegram_daily_card_delivery"),
        Index("ix_telegram_daily_cards_pairing_message", "pairing_id", "telegram_message_id"),
        Index("ix_telegram_daily_cards_pairing_note", "pairing_id", "note_pending_until"),
    )


class TelegramAudioUpload(Base):
    """A durable Telegram file handle for one immutable derived-audio cache key.

    ``cache_key`` is calculated from catalog identities plus observed source
    evidence and encoder settings.  The Telegram handle never contains a
    local path, so this record permits future cards (and other approved chats)
    to reuse an already-uploaded attachment without another conversion or
    cloud upload.
    """

    __tablename__ = "telegram_audio_uploads"
    cache_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id", ondelete="RESTRICT"), nullable=False)
    asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"), nullable=False)
    telegram_file_id: Mapped[str] = mapped_column(String(256), nullable=False, unique=True)
    telegram_file_unique_id: Mapped[str | None] = mapped_column(String(256))
    # Telegram file IDs are scoped to a bot. This is a one-way digest of the
    # configured token, never the token itself; a token rotation triggers a
    # fresh upload rather than sending a stale file ID to a different bot.
    bot_token_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, server_default=text("'legacy'"))
    derived_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("derived_size_bytes > 0 AND derived_size_bytes <= 50000000", name="ck_telegram_audio_upload_size"),
        Index("ix_telegram_audio_uploads_asset", "asset_id"),
    )


class TelegramCallbackAction(Base):
    """Opaque, expiring control binding; callback data is its random ID only."""

    __tablename__ = "telegram_callback_actions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("telegram_daily_cards.id", ondelete="CASCADE"), nullable=False)
    action_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    action_value: Mapped[int | None] = mapped_column(Integer)
    expected_annotation_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[str | None] = mapped_column(String(32))

    __table_args__ = (
        CheckConstraint("action_kind IN ('rating', 'type_toggle', 'background', 'complete', 'add_note')", name="ck_telegram_callback_action_kind"),
        Index("ix_telegram_callback_actions_card", "card_id"),
    )


Index("ix_assets_generation_available", Asset.generation_id, Asset.available)
Index(
    "uq_generation_user_primary_style",
    GenerationUserTag.generation_id,
    unique=True,
    sqlite_where=GenerationUserTag.is_primary.is_(True),
)
