from __future__ import annotations

from .helpers import write_wav


def _catalog_generations(client, media_root):
    first = media_root / "Source One" / "first.wav"
    second = media_root / "Source Two" / "second.wav"
    write_wav(first, comment="Suno id 11111111-1111-4111-8111-111111111111")
    write_wav(second, comment="Suno id 22222222-2222-4222-8222-222222222222")
    source_bytes = {first: first.read_bytes(), second: second.read_bytes()}
    root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
    response = client.post(
        "/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}
    )
    assert response.status_code == 201
    generations = client.get("/api/generations").json()["items"]
    assert len(generations) == 2
    return generations, source_bytes


def test_logical_collection_edits_are_ordered_audited_and_do_not_mutate_source_media(client, media_root):
    generations, source_bytes = _catalog_generations(client, media_root)
    source = client.post("/api/collections", json={"name": "Imported legacy grouping"})
    assert source.status_code == 201
    source_id = source.json()["id"]

    created = client.post(
        "/api/collections",
        json={
            "name": "  Working set  ",
            "description": "  Current review tracks  ",
            "purpose": "review",
            "parent_collection_id": source_id,
            "aliases": ["To review", "Current set"],
            "lineage": [{"related_collection_id": source_id, "relation": "derived_from"}],
        },
    )
    assert created.status_code == 201
    collection = created.json()
    collection_id = collection["id"]
    assert collection["name"] == "Working set"
    assert collection["description"] == "Current review tracks"
    assert collection["aliases"] == ["Current set", "To review"]
    assert collection["parent_collection_id"] == source_id
    assert collection["lineage"][0]["related_collection_id"] == source_id
    lineage_id = collection["lineage"][0]["id"]

    first_id, second_id = (generation["id"] for generation in generations)
    first_member = client.post(
        f"/api/collections/{collection_id}/members",
        json={"expected_revision": 0, "generation_id": first_id},
    )
    assert first_member.status_code == 200
    second_member = client.post(
        f"/api/collections/{collection_id}/members",
        json={"expected_revision": 1, "generation_id": second_id, "position": 0},
    )
    assert second_member.status_code == 200
    assert [item["generation"]["id"] for item in second_member.json()["members"]] == [second_id, first_id]
    assert [item["position"] for item in second_member.json()["members"]] == [0, 1]

    stale = client.patch(
        f"/api/collections/{collection_id}", json={"expected_revision": 0, "name": "Must not apply"}
    )
    assert stale.status_code == 409
    duplicate_member = client.post(
        f"/api/collections/{collection_id}/members",
        json={"expected_revision": 2, "generation_id": first_id},
    )
    assert duplicate_member.status_code == 409

    reordered = client.put(
        f"/api/collections/{collection_id}/members/order",
        json={"expected_revision": 2, "generation_ids": [first_id, second_id]},
    )
    assert reordered.status_code == 200
    assert reordered.json()["revision"] == 3
    removed_lineage = client.request(
        "DELETE",
        f"/api/collections/{collection_id}/lineage/{lineage_id}", json={"expected_revision": 3}
    )
    assert removed_lineage.status_code == 200
    assert removed_lineage.json()["lineage"] == []

    archived = client.request("DELETE", f"/api/collections/{collection_id}", json={"expected_revision": 4})
    assert archived.status_code == 200
    assert archived.json()["archived_at"] is not None
    blocked_edit = client.patch(
        f"/api/collections/{collection_id}", json={"expected_revision": 5, "name": "Nope"}
    )
    assert blocked_edit.status_code == 409
    unarchived = client.post(f"/api/collections/{collection_id}/unarchive", json={"expected_revision": 5})
    assert unarchived.status_code == 200
    assert unarchived.json()["archived_at"] is None
    undone = client.post(f"/api/collections/{collection_id}/history/undo", json={"expected_revision": 6})
    assert undone.status_code == 200
    assert undone.json()["archived_at"] is not None

    history = client.get(f"/api/collections/{collection_id}/history")
    assert history.status_code == 200
    assert [event["action"] for event in history.json()] == [
        "add_member", "add_member", "reorder_members", "remove_lineage", "archive", "unarchive", "undo",
    ]
    assert [event["revision"] for event in history.json()] == [1, 2, 3, 4, 5, 6, 7]
    assert [playlist["original_name"] for playlist in client.get("/api/source-playlists").json()["items"]] == ["Source One", "Source Two"]
    assert all(path.read_bytes() == content for path, content in source_bytes.items())


def test_collection_rejects_ambiguous_aliases_and_hierarchy_cycles(client):
    parent = client.post("/api/collections", json={"name": "Parent"}).json()
    child = client.post(
        "/api/collections", json={"name": "Child", "parent_collection_id": parent["id"]}
    ).json()

    cycle = client.patch(
        f"/api/collections/{parent['id']}",
        json={"expected_revision": 0, "parent_collection_id": child["id"]},
    )
    assert cycle.status_code == 422
    aliases = client.post(
        "/api/collections", json={"name": "Invalid aliases", "aliases": ["Same", " same "]}
    )
    assert aliases.status_code == 422


def test_collection_creation_can_atomically_include_ordered_members(client, media_root):
    generations, source_bytes = _catalog_generations(client, media_root)
    generation_ids = [generation["id"] for generation in reversed(generations)]

    created = client.post(
        "/api/collections",
        json={"name": "Explore result", "generation_ids": generation_ids},
    )
    assert created.status_code == 201
    assert [member["generation"]["id"] for member in created.json()["members"]] == generation_ids
    assert [member["position"] for member in created.json()["members"]] == [0, 1]

    duplicate = client.post(
        "/api/collections",
        json={"name": "Duplicate members", "generation_ids": [generation_ids[0], generation_ids[0]]},
    )
    missing = client.post(
        "/api/collections",
        json={"name": "Missing member", "generation_ids": ["missing-generation"]},
    )
    assert duplicate.status_code == 422
    assert missing.status_code == 422
    names = [collection["name"] for collection in client.get("/api/collections").json()]
    assert names == ["Explore result"]
    assert all(path.read_bytes() == content for path, content in source_bytes.items())
