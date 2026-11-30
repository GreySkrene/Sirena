from __future__ import annotations

from hashlib import sha256

from .helpers import write_wav


def _patch(client, generation, **values):
    return client.patch(
        f"/api/generations/{generation['id']}",
        json={"expected_revision": generation["annotation_revision"], **values},
    )


def _catalog(client, media_root):
    paths = [
        media_root / "Night Drive" / "target.wav",
        media_root / "Night Drive" / "other.wav",
        media_root / "Daylight" / "third.wav",
        media_root / "Daylight" / "fourth.wav",
    ]
    for index, path in enumerate(paths):
        write_wav(path, comment=f"Suno id 00000000-0000-4000-8000-{index:012d}")
    original_bytes = {path: path.read_bytes() for path in paths}
    root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
    assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
    generations = {generation["title"]: generation for generation in client.get("/api/generations").json()["items"]}
    target = _patch(
        client, generations["target"], personal_rating=5, background_to_stunner=6, styles=["Synth Pop"], types=[2]
    )
    assert target.status_code == 200
    assert _patch(
        client, generations["other"], personal_rating=5, background_to_stunner=6, styles=["Synth Pop"], types=[3]).status_code == 200
    assert _patch(
        client, generations["third"], personal_rating=3, background_to_stunner=3, styles=["Rock"], types=[2]).status_code == 200
    assert _patch(
        client, generations["fourth"], personal_rating=4, background_to_stunner=7, styles=["Synth Pop"], types=[2]).status_code == 200
    refreshed = {generation["title"]: generation for generation in client.get("/api/generations").json()["items"]}
    playlists = {playlist["original_name"]: playlist for playlist in client.get("/api/source-playlists").json()["items"]}
    return refreshed, playlists, original_bytes


def test_explore_queue_is_deterministic_temporary_and_does_not_mutate_media(client, media_root):
    generations, _playlists, original_bytes = _catalog(client, media_root)
    payload = {"seed": "replayable-spin", "size": 4}
    first = client.post("/api/explore/queues", json=payload)
    second = client.post("/api/explore/queues", json=payload)
    assert first.status_code == second.status_code == 200
    first_body, second_body = first.json(), second.json()
    first_ids = [item["generation"]["id"] for item in first_body["items"]]
    assert first_ids == [item["generation"]["id"] for item in second_body["items"]]
    expected = sorted(
        (generation["id"] for generation in generations.values()),
        key=lambda generation_id: (sha256(f"replayable-spin\0{generation_id}".encode("utf-8")).hexdigest(), generation_id),
    )
    assert first_ids == expected
    assert first_body["is_any_music"] is True
    assert first_body["matched_count"] == 4
    assert all(item["match_score"] == 0 for item in first_body["items"])
    assert all(item["match_reasons"] == ["Any music: available online"] for item in first_body["items"])
    assert len(first_ids) == len(set(first_ids))
    assert all(path.read_bytes() == content for path, content in original_bytes.items())


def test_explore_queue_hard_filters_and_explanations(client, media_root):
    generations, playlists, original_bytes = _catalog(client, media_root)
    collection = client.post("/api/collections", json={"name": "Explore targets"}).json()
    membership = client.post(
        f"/api/collections/{collection['id']}/members",
        json={"expected_revision": 0, "generation_id": generations["target"]["id"]},
    )
    assert membership.status_code == 200

    queue = client.post(
        "/api/explore/queues",
        json={
            "seed": "hard-filtered",
            "size": 10,
            "filters": {
                "styles": ["synth pop"],
                "personal_rating_floor": 5,
                "background_to_stunner": {"min": 5, "max": 7},
                "types": [2],
                "source_playlist_id": playlists["Night Drive"]["id"],
                "collection_id": collection["id"],
            },
        },
    )
    assert queue.status_code == 200
    body = queue.json()
    assert body["matched_count"] == 1
    assert [item["generation"]["title"] for item in body["items"]] == ["target"]
    item = body["items"][0]
    assert item["match_score"] == 6
    assert item["match_reasons"] == [
        "Style: Synth Pop",
        "Rating 5 meets floor 5",
        "Background-to-Stunner 6 is within 5\u20137",
        "Type 2",
        "Source playlist: Night Drive",
        "Collection: Explore targets",
    ]
    assert all(path.read_bytes() == content for path, content in original_bytes.items())


def test_explore_queue_reports_empty_matches_and_rejects_unsupported_or_invalid_filters(client, media_root):
    _catalog(client, media_root)
    empty = client.post(
        "/api/explore/queues",
        json={"seed": "no-fallback", "filters": {"styles": ["Definitely absent"]}},
    )
    assert empty.status_code == 200
    assert empty.json()["matched_count"] == 0
    assert empty.json()["items"] == []
    assert empty.json()["empty_reason"] == "No online generations match the requested filters."

    assert client.post("/api/explore/queues", json={"seed": "bad", "filters": {"version": "v5"}}).status_code == 422
    assert client.post(
        "/api/explore/queues",
        json={"seed": "bad", "filters": {"background_to_stunner": {"min": 7, "max": 2}}},
    ).status_code == 422


def test_explore_type_filter_uses_effective_types_not_hidden_seed_evidence(client, media_root):
    source = media_root / "2 Star" / "seeded.wav"
    write_wav(source)
    root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
    assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
    generation = client.get("/api/generations").json()["items"][0]
    assert generation["types"] == [2]
    hidden = _patch(client, generation, types=[])
    assert hidden.status_code == 200

    queue = client.post("/api/explore/queues", json={"seed": "effective-types", "filters": {"types": [2]}})
    assert queue.status_code == 200
    assert queue.json()["items"] == []
    assert source.read_bytes()  # The Explore request only read catalog state.


def test_playlist_styles_are_provenance_preserving_inherited_explore_styles(client, media_root):
    """Playlist defaults enrich queue matching without becoming direct song tags."""
    shared_uuid = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
    ambient = media_root / "Ambient collection" / "shared.wav"
    epic = media_root / "Epic collection" / "copy.wav"
    write_wav(ambient, comment=f"Suno id {shared_uuid}")
    write_wav(epic, comment=f"Suno id {shared_uuid}")
    original_bytes = {ambient: ambient.read_bytes(), epic: epic.read_bytes()}
    root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
    assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201

    playlists = {item["original_name"]: item for item in client.get("/api/source-playlists").json()["items"]}
    ambient_update = client.patch(
        f"/api/source-playlists/{playlists['Ambient collection']['id']}/styles",
        json={"expected_revision": 0, "styles": ["Calm", "Ambient"]},
    )
    assert ambient_update.status_code == 200
    assert ambient_update.json()["style_revision"] == 1
    assert ambient_update.json()["styles"] == ["Ambient", "Calm"]
    assert ambient_update.json()["style_assignments"][0]["source"] == "manual"
    assert "Manually assigned in Sirena" in ambient_update.json()["style_assignments"][0]["provenance"]
    epic_update = client.patch(
        f"/api/source-playlists/{playlists['Epic collection']['id']}/styles",
        json={"expected_revision": 0, "styles": ["Cinematic"]},
    )
    assert epic_update.status_code == 200
    stale = client.patch(
        f"/api/source-playlists/{playlists['Epic collection']['id']}/styles",
        json={"expected_revision": 0, "styles": ["Epic"]},
    )
    assert stale.status_code == 409

    generation = client.get("/api/generations").json()["items"][0]
    assert generation["styles"] == []
    assert generation["direct_styles"] == []
    assert generation["effective_styles"] == ["Ambient", "Calm", "Cinematic"]
    inherited = generation["inherited_styles"]
    assert [(item["source_playlist_name"], item["value"]) for item in inherited] == [
        ("Ambient collection", "Ambient"),
        ("Ambient collection", "Calm"),
        ("Epic collection", "Cinematic"),
    ]
    assert all(item["source"] == "manual" for item in inherited)

    direct = _patch(client, generation, styles=["Dream Pop"])
    assert direct.status_code == 200
    assert direct.json()["styles"] == ["Dream Pop"]
    assert direct.json()["direct_styles"] == ["Dream Pop"]
    assert direct.json()["effective_styles"] == ["Dream Pop", "Ambient", "Calm", "Cinematic"]
    # Replacing a playlist default retains direct song annotation ownership.
    replace = client.patch(
        f"/api/source-playlists/{playlists['Ambient collection']['id']}/styles",
        json={"expected_revision": 1, "styles": ["Quiet"]},
    )
    assert replace.status_code == 200
    refreshed = client.get(f"/api/generations/{generation['id']}").json()
    assert refreshed["styles"] == ["Dream Pop"]
    assert refreshed["effective_styles"] == ["Dream Pop", "Quiet", "Cinematic"]

    queue = client.post("/api/explore/queues", json={"seed": "playlist-styles", "filters": {"styles": ["cinematic"]}})
    assert queue.status_code == 200
    assert queue.json()["matched_count"] == 1
    assert queue.json()["items"][0]["match_reasons"] == ["Style: Cinematic"]
    assert all(path.read_bytes() == content for path, content in original_bytes.items())
