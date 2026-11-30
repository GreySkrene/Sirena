from __future__ import annotations

from .helpers import write_wav


def _catalog(client, media_root, count: int = 1):
    paths = []
    for index in range(count):
        path = media_root / "Library" / f"track-{index}.wav"
        write_wav(path)
        paths.append(path)
    root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
    assert client.post("/api/scans", json={"library_root_id": root["id"], "mode": "sample", "sample_limit": 25}).status_code == 201
    return client.get("/api/generations").json()["items"], paths


def _patch(client, generation, **values):
    return client.patch(f"/api/generations/{generation['id']}", json={"expected_revision": generation["annotation_revision"], **values})


def test_organize_annotation_snapshot_undo_and_media_safety(client, media_root):
    generation, paths = _catalog(client, media_root)
    original = paths[0].read_bytes()
    response = _patch(
        client, generation[0], personal_rating=4, background_to_stunner=6, suno_version="v5.5",
        notes="  a useful note  ", styles=["Synth Pop"], primary_style="synth pop",
        moods=["Bright"], issues=["Long intro"], types=[2],
    )
    assert response.status_code == 200
    changed = response.json()
    assert changed["notes"] == "a useful note"
    assert changed["styles"] == ["Synth Pop"]
    assert changed["primary_style"] == "Synth Pop"
    assert changed["moods"] == ["Bright"]
    assert changed["issues"] == ["Long intro"]
    assert changed["suno_version"] == "v5.5"
    assert changed["version_source"] == "manual"
    assert changed["version_confidence"] == "authoritative"
    history = client.get(f"/api/generations/{changed['id']}/annotation-history").json()
    assert history[0]["before"]["notes"] is None
    assert history[0]["after"]["background_to_stunner"] == 6
    assert history[0]["after"]["suno_version"] == "v5.5"
    assert "version" in history[0]["summary"]
    assert "rating" in history[0]["summary"]

    stale = client.post(f"/api/generations/{changed['id']}/annotation-history/undo", json={"expected_revision": 0})
    assert stale.status_code == 409, stale.text
    undone = client.post(f"/api/generations/{changed['id']}/annotation-history/undo", json={"expected_revision": 1})
    assert undone.status_code == 200
    assert undone.json()["annotation_revision"] == 2
    assert undone.json()["personal_rating"] is None
    assert undone.json()["styles"] == []
    assert undone.json()["suno_version"] is None
    assert undone.json()["version_source"] is None
    history = client.get(f"/api/generations/{changed['id']}/annotation-history").json()
    assert [event["revision"] for event in history] == [1, 2]
    assert history[0]["action"] == "edit"
    assert history[1]["action"] == "undo"
    assert history[1]["undone_revision"] == 1
    assert paths[0].read_bytes() == original


def test_organize_validation_persisted_items_and_state(client, media_root):
    generations, _paths = _catalog(client, media_root, 6)
    assert client.post("/api/organize/batches", json={"mode": "focused", "size": 5}).status_code == 422
    assert client.post("/api/organize/batches", json={"mode": "focused", "size": 5, "filters": {}}).status_code == 422
    assert client.post("/api/organize/batches", json={"mode": "balanced", "size": 4}).status_code == 422
    assert client.post("/api/organize/batches", json={"mode": "focused", "size": 5, "filters": {"types": [9]}}).status_code == 422

    batch = client.post("/api/organize/batches", json={"mode": "discovery", "size": 5}).json()
    assert len(batch["items"]) == 5
    ids = [item["generation"]["id"] for item in batch["items"]]
    assert len(ids) == len(set(ids))
    fetched = client.get(f"/api/organize/batches/{batch['id']}").json()
    assert [item["generation"]["id"] for item in fetched["items"]] == ids
    replacement = client.post("/api/organize/batches", json={"mode": "discovery", "size": 5}).json()
    replacement_ids = [item["generation"]["id"] for item in replacement["items"]]
    assert next(generation["id"] for generation in generations if generation["id"] not in ids) == replacement_ids[0]
    changed = client.patch(f"/api/organize/batches/{batch['id']}/items/{ids[0]}", json={"state": "completed"})
    assert changed.status_code == 200
    assert changed.json()["items"][0]["state"] == "completed"
    assert {item["generation"]["id"] for item in batch["items"]}.issubset({item["id"] for item in generations})


def test_daily_ten_is_date_stable_validated_and_never_changes_media(client, media_root):
    _generations, paths = _catalog(client, media_root, 10)
    originals = [path.read_bytes() for path in paths]

    assert client.get("/api/daily-10?date=2026-02-30").status_code == 422
    assert client.get("/api/daily-10?date=02-28-2026").status_code == 422

    first = client.get("/api/daily-10?date=2026-02-28")
    assert first.status_code == 200, first.text
    batch = first.json()
    assert batch["mode"] == "balanced"
    assert batch["size"] == 10
    assert batch["filters"] == {"daily_date": "2026-02-28"}
    assert len(batch["items"]) == 10
    assert len({item["generation"]["id"] for item in batch["items"]}) == 10

    same_day = client.get("/api/daily-10?date=2026-02-28")
    assert same_day.status_code == 200
    assert same_day.json()["id"] == batch["id"]
    assert [item["generation"]["id"] for item in same_day.json()["items"]] == [item["generation"]["id"] for item in batch["items"]]

    another_day = client.get("/api/daily-10?date=2026-03-01")
    assert another_day.status_code == 200
    assert another_day.json()["id"] != batch["id"]
    assert len(another_day.json()["items"]) == 10
    assert [path.read_bytes() for path in paths] == originals
