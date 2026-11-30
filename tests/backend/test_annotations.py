from __future__ import annotations

from .helpers import write_wav


def _generation(client, media_root, folder: str = "Library") -> dict[str, object]:
    write_wav(media_root / folder / "song.wav")
    root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
    response = client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25})
    assert response.status_code == 201
    return client.get("/api/generations").json()["items"][0]


def _patch(client, generation: dict[str, object], **changes):
    return client.patch(
        f"/api/generations/{generation['id']}",
        json={"expected_revision": generation["annotation_revision"], **changes},
    )


def test_rating_and_types_are_independent_and_multiple_types_are_supported(client, media_root):
    generation = _generation(client, media_root)
    updated = _patch(client, generation, personal_rating=4, types=[0, 2, 5])
    assert updated.status_code == 200
    assert updated.json()["personal_rating"] == 4
    assert updated.json()["types"] == [0, 2, 5]
    assert updated.json()["seeded_types"] == []
    assert updated.json()["annotation_revision"] == 1
    assert updated.json()["availability"] == "online"
    assert updated.json()["duration_ms"] is not None
    assert updated.json()["source_playlist_names"] == ["Library"]

    rating_only = _patch(client, updated.json(), personal_rating=None)
    assert rating_only.status_code == 200
    assert rating_only.json()["personal_rating"] is None
    assert rating_only.json()["types"] == [0, 2, 5]
    assert rating_only.json()["annotation_revision"] == 2


def test_explicit_removal_hides_seed_but_preserves_provenance(client, media_root):
    generation = _generation(client, media_root, "5 Star")
    assert generation["types"] == [5]
    assert generation["seeded_types"] == [5]

    unchanged = _patch(client, generation, types=[5])
    assert unchanged.status_code == 200
    assert unchanged.json()["annotation_revision"] == 0

    updated = _patch(client, unchanged.json(), types=[])
    assert updated.status_code == 200
    assert updated.json()["types"] == []
    assert updated.json()["seeded_types"] == [5]

    # A re-scan finds the same immutable source evidence but cannot re-add it.
    root_id = client.get("/api/library-roots").json()[0]["id"]
    assert client.post("/api/scans", json={"library_root_id": root_id, "mode": "sample", "sample_limit": 25}).status_code == 201
    assert client.get(f"/api/generations/{generation['id']}").json()["types"] == []
    assert client.get(f"/api/generations/{generation['id']}/annotation-history").json()[0]["before"]["types"] == [5]


def test_annotation_validation_stale_noop_and_history(client, media_root):
    generation = _generation(client, media_root)
    generation_id = generation["id"]

    for invalid in ({"personal_rating": 0}, {"personal_rating": 6}, {"types": [-1]}, {"types": [6]}, {"types": [1, 1]}, {"suno_version": "v9"}):
        response = _patch(client, generation, **invalid)
        assert response.status_code == 422

    first = _patch(client, generation, personal_rating=3)
    assert first.status_code == 200
    stale = _patch(client, generation, types=[1])
    assert stale.status_code == 409

    no_op = _patch(client, first.json(), personal_rating=3)
    assert no_op.status_code == 200
    assert no_op.json()["annotation_revision"] == 1
    typed = _patch(client, no_op.json(), types=[1, 4])
    assert typed.status_code == 200
    repeated_types = _patch(client, typed.json(), types=[1, 4])
    assert repeated_types.status_code == 200
    assert repeated_types.json()["annotation_revision"] == 2
    history = client.get(f"/api/generations/{generation_id}/annotation-history")
    assert history.status_code == 200
    assert [event["revision"] for event in history.json()] == [1, 2]
    assert history.json()[0]["before"] == {
        "personal_rating": None, "types": [], "background_to_stunner": None,
        "suno_version": None, "version_source": None, "version_confidence": None, "version_explanation": None,
        "notes": None, "styles": [], "primary_style": None, "moods": [], "issues": [],
    }
    assert history.json()[0]["after"]["personal_rating"] == 3
    assert history.json()[0]["after"]["types"] == []
    assert history.json()[1]["after"]["personal_rating"] == 3
    assert history.json()[1]["after"]["types"] == [1, 4]


def test_annotation_patch_rejects_empty_edit(client, media_root):
    generation = _generation(client, media_root)
    response = _patch(client, generation)
    assert response.status_code == 422
