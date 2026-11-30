"""Narrow, read-only catalog contract for a future local companion.

This module deliberately exposes a smaller schema than the browser API.  The
companion can discover and recommend catalog entries, but it cannot receive
media locations, filenames, source URLs, free-form notes, scanner controls,
streams, or mutation endpoints.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, selectinload

from .models import Asset, Collection, CollectionGenerationMembership, Generation
from .recommendations import interpret_catalog_request


class CompanionExploreBackgroundToStunnerRange(BaseModel):
    """The safe companion subset of the catalog's 1--7 spectrum filter."""

    model_config = ConfigDict(extra="forbid")

    min: int = Field(ge=1, le=7)
    max: int = Field(ge=1, le=7)

    @model_validator(mode="after")
    def validate_order(self) -> "CompanionExploreBackgroundToStunnerRange":
        if self.min > self.max:
            raise ValueError("background_to_stunner.min must be less than or equal to max")
        return self


class CompanionExploreFilters(BaseModel):
    """Only filters that do not reveal imported source locations are allowed."""

    model_config = ConfigDict(extra="forbid")

    styles: list[str] | None = None
    personal_rating_floor: int | None = Field(default=None, ge=1, le=5)
    background_to_stunner: CompanionExploreBackgroundToStunnerRange | None = None
    types: list[int] | None = None
    collection_id: str | None = Field(default=None, min_length=1, max_length=36)

    @model_validator(mode="after")
    def validate_types(self) -> "CompanionExploreFilters":
        if self.types is not None:
            if not self.types or any(value < 0 or value > 5 for value in self.types):
                raise ValueError("types must contain values between 0 and 5")
            if len(set(self.types)) != len(self.types):
                raise ValueError("types must be unique")
        return self


class CompanionExplorePreview(BaseModel):
    """A bounded, non-persisted request for existing Explore logic."""

    model_config = ConfigDict(extra="forbid")

    seed: str = Field(min_length=1, max_length=255)
    size: int = Field(default=10, ge=1, le=25)
    filters: CompanionExploreFilters | None = None


class CompanionRecommendationInterpretation(BaseModel):
    """A read-only natural-language request for deterministic retrieval."""

    model_config = ConfigDict(extra="forbid")

    request: str = Field(min_length=1, max_length=500)


SafeTrackSerializer = Callable[[Session, Generation], dict[str, Any]]
ExplorePreviewCreator = Callable[[str, int, dict[str, Any] | None, Session], dict[str, Any]]


def redact_generation(document: dict[str, Any]) -> dict[str, Any]:
    """Return the intentionally small, assistant-safe generation representation."""

    allowed = (
        "id",
        "title",
        "personal_rating",
        "types",
        "background_to_stunner",
        "styles",
        "primary_style",
        "moods",
        "issues",
        "available",
        "availability",
        "duration_ms",
    )
    return {field: document.get(field) for field in allowed}


def _redact_explore_queue(queue: dict[str, Any]) -> dict[str, Any]:
    """Keep deterministic Explore metadata while removing browser-only details."""

    return {
        "seed": queue["seed"],
        "size": queue["size"],
        "filters": queue["filters"],
        "is_any_music": queue["is_any_music"],
        "online_candidate_count": queue["online_candidate_count"],
        "matched_count": queue["matched_count"],
        "empty_reason": queue["empty_reason"],
        "items": [
            {
                "position": item["position"],
                "match_score": item["match_score"],
                "match_reasons": item["match_reasons"],
                "track": redact_generation(item["generation"]),
            }
            for item in queue["items"]
        ],
    }


def build_companion_router(
    *,
    session_dependency: Callable[[], Iterator[Session]],
    serialize_track: SafeTrackSerializer,
    create_explore_preview: ExplorePreviewCreator,
) -> APIRouter:
    """Build the companion router from application-owned services.

    Keeping the dependency and existing Explore implementation injected makes
    this module independent from the browser application's startup wiring.
    """

    router = APIRouter(prefix="/api/companion/v1", tags=["companion"])

    @router.get("/status")
    def status(session: Session = Depends(session_dependency)) -> dict[str, Any]:
        online = exists(select(Asset.id).where(Asset.generation_id == Generation.id, Asset.available.is_(True)))
        return {
            "service": "sirena",
            "contract_version": "v1",
            "read_only": True,
            "catalog": {
                "track_count": session.scalar(select(func.count()).select_from(Generation)) or 0,
                "online_track_count": session.scalar(select(func.count()).select_from(Generation).where(online)) or 0,
                "active_collection_count": session.scalar(
                    select(func.count()).select_from(Collection).where(Collection.archived_at.is_(None))
                ) or 0,
            },
            "capabilities": [
                "track_search", "track_lookup", "collection_list", "explore_preview",
                "recommendation_interpretation",
            ],
        }

    def bounded_track_search(query: str, limit: int, session: Session) -> dict[str, Any]:
        """Search titles with the same literal, bounded semantics everywhere."""
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = session.scalars(
            select(Generation)
            .options(selectinload(Generation.assets))
            .where(Generation.title.ilike(f"%{escaped}%", escape="\\"))
            .order_by(func.lower(Generation.title), Generation.id)
            .limit(limit)
        ).all()
        return {"query": query, "limit": limit, "tracks": [serialize_track(session, generation) for generation in rows]}

    @router.get("/tracks/search")
    def search_tracks(
        q: str = Query(min_length=1, max_length=200),
        limit: int = Query(default=10, ge=1, le=25),
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        query = q.strip()
        if not query:
            raise HTTPException(status_code=422, detail="q cannot be blank")
        # Treat wildcard characters literally so an accidental '%' does not
        # expand a user's request into an unbounded catalog disclosure.
        return bounded_track_search(query, limit, session)

    @router.get("/tracks/{generation_id}")
    def get_track(generation_id: str, session: Session = Depends(session_dependency)) -> dict[str, Any]:
        generation = session.scalar(
            select(Generation).options(selectinload(Generation.assets)).where(Generation.id == generation_id)
        )
        if generation is None:
            raise HTTPException(status_code=404, detail="track not found")
        return serialize_track(session, generation)

    @router.get("/collections")
    def list_collections(
        include_archived: bool = False,
        session: Session = Depends(session_dependency),
    ) -> list[dict[str, Any]]:
        query = (
            select(Collection, func.count(CollectionGenerationMembership.id))
            .outerjoin(CollectionGenerationMembership, CollectionGenerationMembership.collection_id == Collection.id)
            .group_by(Collection.id)
            .order_by(Collection.name, Collection.id)
        )
        if not include_archived:
            query = query.where(Collection.archived_at.is_(None))
        return [
            {
                "id": collection.id,
                "name": collection.name,
                "member_count": member_count,
                "archived": collection.archived_at is not None,
            }
            for collection, member_count in session.execute(query).all()
        ]

    @router.post("/explore/preview")
    def preview_explore(
        payload: CompanionExplorePreview,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        filters = payload.filters.model_dump(mode="json", exclude_none=True) if payload.filters else None
        try:
            queue = create_explore_preview(payload.seed, payload.size, filters, session)
        except ValidationError as error:
            # The browser Explore request owns the full validation semantics.
            # Convert its programmatic Pydantic validation into a normal API
            # client error rather than leaking an internal exception.
            raise HTTPException(status_code=422, detail=error.errors()) from error
        return _redact_explore_queue(queue)

    @router.post("/recommendations/interpret")
    def interpret_recommendation(
        payload: CompanionRecommendationInterpretation,
        session: Session = Depends(session_dependency),
    ) -> dict[str, Any]:
        """Interpret catalog language then use only deterministic retrieval.

        This endpoint neither invokes a model nor changes a track. A future
        local-model adapter can submit a separately validated ``CatalogIntent``
        to the same executor, but all selection remains Sirena-owned.
        """
        intent = interpret_catalog_request(payload.request)
        response: dict[str, Any] = {"intent": intent.model_dump(mode="json")}
        if intent.action == "recommend":
            filters = intent.filters.model_dump(mode="json", exclude_none=True) if intent.filters else None
            seed = f"recommendation-v1:{' '.join(payload.request.split()).casefold()}"
            response["recommendations"] = _redact_explore_queue(
                create_explore_preview(seed, intent.size, filters, session)
            )
        elif intent.action == "title_search":
            response["search"] = bounded_track_search(intent.query or "", 10, session)
        elif intent.action == "list_collections":
            response["collections"] = list_collections(session=session)
        # Daily/status are represented but not executed here: delivery and
        # connection state stay owned by the Telegram adapter. Clarification
        # is likewise data only, with no side effect or model explanation.
        return response

    return router
