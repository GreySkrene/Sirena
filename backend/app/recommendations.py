"""Safe, deterministic interpretation for read-only catalog recommendations.

This is deliberately not an agent: it cannot access a database, choose a
track, send a Telegram message, or make a mutation.  It turns a small set of
well-understood requests into a strictly validated intent.  The owning caller
performs bounded search/ranking and decides how (or whether) to present it.

An optional local model may be used as a parser later, but its JSON must first
pass :func:`normalize_model_intent`; deterministic parsing remains the default.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator


IntentAction = Literal["recommend", "title_search", "list_collections", "daily", "status", "clarify"]


class RecommendationBackgroundRange(BaseModel):
    """The only supported Background-to-Stunner filter."""

    model_config = ConfigDict(extra="forbid")

    min: int = Field(ge=1, le=7)
    max: int = Field(ge=1, le=7)

    @model_validator(mode="after")
    def ordered(self) -> "RecommendationBackgroundRange":
        if self.min > self.max:
            raise ValueError("background_to_stunner.min must be less than or equal to max")
        return self


class RecommendationFilters(BaseModel):
    """Catalog facts safe for deterministic Explore ranking."""

    model_config = ConfigDict(extra="forbid")

    styles: list[str] | None = None
    personal_rating_floor: int | None = Field(default=None, ge=1, le=5)
    background_to_stunner: RecommendationBackgroundRange | None = None
    types: list[int] | None = None
    collection_id: str | None = Field(default=None, min_length=1, max_length=36)

    @model_validator(mode="after")
    def types_are_known_values(self) -> "RecommendationFilters":
        if self.types is not None:
            if not self.types or any(value < 0 or value > 5 for value in self.types):
                raise ValueError("types must contain values between 0 and 5")
            if len(set(self.types)) != len(self.types):
                raise ValueError("types must be unique")
        return self


class CatalogIntent(BaseModel):
    """A strict read-only instruction for a catalog-facing adapter."""

    model_config = ConfigDict(extra="forbid")

    action: IntentAction
    size: int = Field(default=1, ge=1, le=10)
    query: str | None = Field(default=None, max_length=200)
    filters: RecommendationFilters | None = None
    clarification: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def action_has_only_safe_relevant_fields(self) -> "CatalogIntent":
        if self.action == "recommend":
            if self.query is not None or self.clarification is not None:
                raise ValueError("recommend intents cannot include query or clarification")
        elif self.action == "title_search":
            if not self.query or not self.query.strip() or self.filters is not None or self.clarification is not None:
                raise ValueError("title_search requires a query and no filters or clarification")
            self.size = 1
            self.query = self.query.strip()
        elif self.action == "daily":
            if self.query is not None or self.filters is not None or self.clarification is not None:
                raise ValueError("daily cannot include query, filters, or clarification")
            self.size = 10
        elif self.action in {"list_collections", "status"}:
            if self.query is not None or self.filters is not None or self.clarification is not None:
                raise ValueError(f"{self.action} cannot include query, filters, or clarification")
            self.size = 1
        else:  # clarify
            if self.query is not None or self.filters is not None:
                raise ValueError("clarify cannot include query or filters")
            if not self.clarification or not self.clarification.strip():
                raise ValueError("clarify requires a brief clarification")
            self.size = 1
            self.clarification = self.clarification.strip()
        return self


_UNSAFE_REQUEST = re.compile(
    r"\b(rate|rating|classif(?:y|ication)|tag|note|delete|remove|rename|move|edit|set|update|complete|finish|mark)\b",
    re.IGNORECASE,
)
_UNSUPPORTED_SEMANTICS = re.compile(r"\b(mood|chill|sounds?\s+like|similar\s+to|artist|genre)\b", re.IGNORECASE)
_TITLE_SEARCH = re.compile(
    r"\b(?:find|search(?:\s+for)?|play)\s+(?:songs?\s+(?:with\s+)?)?(.+?)(?:\s+in\s+(?:the\s+)?title)?[.!?]*$",
    re.IGNORECASE,
)
_RATING = re.compile(
    r"\b(?:rated?\s+(?:at\s+least\s+)?(?P<rated>[1-5]|one|two|three|four|five)\b|(?P<stars>[1-5]|one|two|three|four|five)[ -]?stars?\b)",
    re.IGNORECASE,
)
_TYPE = re.compile(r"\btype\s*([0-5])\b", re.IGNORECASE)
_COUNT = re.compile(
    r"\b([1-9]|10|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:(?:type\s*[0-5]|[1-5][ -]?stars?)\s+)?(?:songs?|tracks?)\b",
    re.IGNORECASE,
)
_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def _number(value: str) -> int:
    return _NUMBER_WORDS.get(value.casefold(), int(value) if value.isdigit() else 1)


def clarification(message: str) -> CatalogIntent:
    return CatalogIntent(action="clarify", clarification=message)


def interpret_catalog_request(request: str) -> CatalogIntent:
    """Interpret only catalog language backed by current deterministic fields.

    This deliberately clarifies semantic listening, moods, artist similarity,
    and every mutation. An LLM cannot honestly infer those missing catalog
    facts, and a title search is preferable to pretending a requested track is
    playable or known.
    """
    text = " ".join(request.split())
    if not text:
        return clarification("Tell me a title to find, or ask for songs by rating, Type, or Background-to-Stunner.")
    if _UNSAFE_REQUEST.search(text):
        return clarification("Ratings, Types, notes, and library changes stay in Sirena's secure controls; I can only make read-only suggestions.")
    if _UNSUPPORTED_SEMANTICS.search(text):
        return clarification("I do not have reliable audio-similarity or mood data yet. Try a title, rating, Type, or Background-to-Stunner request.")
    # Phone keyboards commonly use a typographic apostrophe in “today’s”.
    # Normalize only that punctuation before matching supported phrases.
    lowered = text.casefold().replace("’", "'")
    if "collection" in lowered and any(word in lowered for word in ("show", "list", "what", "which")):
        return CatalogIntent(action="list_collections")
    if "daily" in lowered or "today's ten" in lowered or "todays ten" in lowered:
        return CatalogIntent(action="daily")
    if any(phrase in lowered for phrase in ("connected", "connection", "status")) and "song" not in lowered:
        return CatalogIntent(action="status")
    title = _TITLE_SEARCH.search(text)
    if title:
        query = title.group(1).strip(" '\"")
        if query:
            return CatalogIntent(action="title_search", query=query)

    rating = _RATING.search(text)
    type_match = _TYPE.search(text)
    wants_song = bool(re.search(r"\b(song|songs|track|tracks|recommend|recommendation|give|send|pick)\b", lowered))
    if wants_song or rating or type_match or "stunner" in lowered:
        filters: dict[str, Any] = {}
        if rating:
            filters["personal_rating_floor"] = _number(rating.group("rated") or rating.group("stars"))
        if type_match:
            filters["types"] = [int(type_match.group(1))]
        if "stunner" in lowered:
            filters["background_to_stunner"] = {"min": 6, "max": 7}
        count = _COUNT.search(text)
        return CatalogIntent(action="recommend", size=_number(count.group(1)) if count else 1,
                             filters=RecommendationFilters.model_validate(filters) if filters else None)
    return clarification("I can find a title or recommend online songs using your ratings, Types, or Background-to-Stunner.")


def normalize_model_intent(candidate: object) -> CatalogIntent:
    """Validate optional model JSON; unsafe/invalid output becomes clarification.

    A local model never receives direct catalog/database access. It may propose
    this object, but callers must run catalog lookup/ranking themselves.
    """
    try:
        return CatalogIntent.model_validate(candidate)
    except ValidationError:
        return clarification("I could not safely interpret that request. Try a title, rating, Type, or Background-to-Stunner request.")
