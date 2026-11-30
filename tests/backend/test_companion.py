from __future__ import annotations

from app.recommendations import interpret_catalog_request, normalize_model_intent
from .helpers import write_wav


SAFE_TRACK_FIELDS = {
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
}


def _patch(client, generation, **values):
    return client.patch(
        f"/api/generations/{generation['id']}",
        json={"expected_revision": generation["annotation_revision"], **values},
    )


def _catalog(client, media_root):
    alpha = media_root / "Album A" / "alpha.wav"
    beta = media_root / "Album B" / "beta.wav"
    write_wav(alpha, comment="Suno id 00000000-0000-4000-8000-000000000001")
    write_wav(beta, comment="Suno id 00000000-0000-4000-8000-000000000002")
    original_bytes = {alpha: alpha.read_bytes(), beta: beta.read_bytes()}
    root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
    assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
    generations = {item["title"]: item for item in client.get("/api/generations").json()["items"]}
    edited = _patch(
        client,
        generations["alpha"],
        personal_rating=5,
        background_to_stunner=6,
        styles=["Synth Pop"],
        moods=["Hopeful"],
        issues=["Private issue"],
        types=[2],
        notes="This private note must never reach the companion.",
    )
    assert edited.status_code == 200
    return {item["title"]: item for item in client.get("/api/generations").json()["items"]}, original_bytes


def test_companion_status_search_and_track_lookup_are_bounded_and_redacted(client, media_root):
    generations, _original_bytes = _catalog(client, media_root)

    status = client.get("/api/companion/v1/status")
    assert status.status_code == 200
    assert status.json() == {
        "service": "sirena",
        "contract_version": "v1",
        "read_only": True,
        "catalog": {"track_count": 2, "online_track_count": 2, "active_collection_count": 0},
        "capabilities": [
            "track_search", "track_lookup", "collection_list", "explore_preview",
            "recommendation_interpretation",
        ],
    }

    search = client.get("/api/companion/v1/tracks/search", params={"q": "alp", "limit": 1})
    assert search.status_code == 200
    assert search.json()["query"] == "alp"
    assert len(search.json()["tracks"]) == 1
    track = search.json()["tracks"][0]
    assert track["id"] == generations["alpha"]["id"]
    assert set(track) == SAFE_TRACK_FIELDS
    assert "notes" not in track
    assert "assets" not in track
    assert "suno_uuid" not in track
    assert "source_playlist_names" not in track
    assert "filename" not in track

    lookup = client.get(f"/api/companion/v1/tracks/{generations['alpha']['id']}")
    assert lookup.status_code == 200
    assert lookup.json() == track
    assert client.get("/api/companion/v1/tracks/not-a-track").status_code == 404
    assert client.get("/api/companion/v1/tracks/search", params={"q": "   "}).status_code == 422
    # SQL wildcard characters are literal search terms, not a way to list the
    # catalog outside the endpoint's explicit bounded search behavior.
    assert client.get("/api/companion/v1/tracks/search", params={"q": "%"}).json()["tracks"] == []


def test_companion_lists_minimal_collections_and_explore_preview_reuses_read_only_explore(client, media_root):
    generations, original_bytes = _catalog(client, media_root)
    current = client.post(
        "/api/collections",
        json={"name": "Assistant friendly", "description": "Do not expose this private description", "aliases": ["secret alias"]},
    ).json()
    assert client.post(
        f"/api/collections/{current['id']}/members",
        json={"expected_revision": 0, "generation_id": generations["alpha"]["id"]},
    ).status_code == 200
    archived = client.post("/api/collections", json={"name": "Archived collection"}).json()
    assert client.post(f"/api/collections/{archived['id']}/archive", json={"expected_revision": 0}).status_code == 200

    listed = client.get("/api/companion/v1/collections")
    assert listed.status_code == 200
    assert listed.json() == [{"id": current["id"], "name": "Assistant friendly", "member_count": 1, "archived": False}]
    all_collections = client.get("/api/companion/v1/collections", params={"include_archived": True}).json()
    assert [item["id"] for item in all_collections] == [archived["id"], current["id"]]
    assert all(set(item) == {"id", "name", "member_count", "archived"} for item in all_collections)

    response = client.post(
        "/api/companion/v1/explore/preview",
        json={
            "seed": "companion-proof",
            "size": 10,
            "filters": {"styles": ["Synth Pop"], "types": [2], "collection_id": current["id"]},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["matched_count"] == 1
    assert body["items"][0]["track"]["id"] == generations["alpha"]["id"]
    assert set(body["items"][0]["track"]) == SAFE_TRACK_FIELDS
    assert "generation" not in body["items"][0]
    assert "notes" not in body["items"][0]["track"]
    assert client.post(
        "/api/companion/v1/explore/preview",
        json={"seed": "forbidden-filter", "filters": {"source_playlist_id": "nope"}},
    ).status_code == 422
    assert all(path.read_bytes() == content for path, content in original_bytes.items())


def test_deterministic_recommendation_interpretation_reuses_redacted_explore(client, media_root):
    generations, original_bytes = _catalog(client, media_root)

    recommendation = client.post(
        "/api/companion/v1/recommendations/interpret",
        json={"request": "Give me a five-star Type 2 stunner song."},
    )
    assert recommendation.status_code == 200
    body = recommendation.json()
    assert body["intent"]["action"] == "recommend"
    assert body["intent"]["filters"] == {
        "styles": None,
        "personal_rating_floor": 5,
        "background_to_stunner": {"min": 6, "max": 7},
        "types": [2],
        "collection_id": None,
    }
    queue = body["recommendations"]
    assert queue["matched_count"] == 1
    assert queue["items"][0]["track"]["id"] == generations["alpha"]["id"]
    assert set(queue["items"][0]["track"]) == SAFE_TRACK_FIELDS
    assert "notes" not in str(queue)

    title = client.post(
        "/api/companion/v1/recommendations/interpret",
        json={"request": "Find songs with alpha in the title."},
    ).json()
    assert title["intent"]["action"] == "title_search"
    assert title["search"]["tracks"][0]["id"] == generations["alpha"]["id"]

    # These requests are represented as a clarification, never as an implied
    # semantic match or a model-authorized catalog/source mutation.
    for request in (
        "Something chill that sounds like Boards of Canada.",
        "Delete every bad track.",
        "Set the current song to Type 2.",
        "Complete this song.",
    ):
        response = client.post("/api/companion/v1/recommendations/interpret", json={"request": request})
        assert response.status_code == 200
        assert response.json()["intent"]["action"] == "clarify"
        assert "recommendations" not in response.json()
    assert all(path.read_bytes() == content for path, content in original_bytes.items())


def test_catalog_intent_parser_is_deterministic_and_rejects_invalid_model_output():
    assert interpret_catalog_request("A stunner I rated at least four.").model_dump(mode="json") == {
        "action": "recommend",
        "size": 1,
        "query": None,
        "filters": {
            "styles": None,
            "personal_rating_floor": 4,
            "background_to_stunner": {"min": 6, "max": 7},
            "types": None,
            "collection_id": None,
        },
        "clarification": None,
    }
    assert interpret_catalog_request("Play Ocean.").model_dump(mode="json")["query"] == "Ocean"
    assert interpret_catalog_request("Send three Type 2 songs.").size == 3
    assert interpret_catalog_request("Mark this song complete.").action == "clarify"
    # Extra fields and a mutation-shaped proposal cannot escape the strict
    # boundary even if a future local model returns them.
    rejected = normalize_model_intent({"action": "recommend", "size": 1, "danger": "delete"})
    assert rejected.action == "clarify"
