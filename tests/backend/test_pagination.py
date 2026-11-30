from __future__ import annotations

from .helpers import write_wav


def _sample(client, media_root, *, limit: int = 500) -> None:
    root = client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
    response = client.post(
        "/api/scans",
        json={"library_root_id": root["id"], "mode": "sample", "sample_limit": limit},
    )
    assert response.status_code == 201, response.text


def test_generation_pages_are_bounded_and_report_filtered_totals(client, media_root):
    for index in range(105):
        write_wav(media_root / "Library" / f"track-{index:03}.wav")
    _sample(client, media_root)

    first = client.get("/api/generations").json()
    second = client.get("/api/generations", params={"page": 2}).json()
    searched = client.get("/api/generations", params={"search": "track-104"}).json()

    assert (first["total"], first["page"], first["page_size"], first["pages"]) == (105, 1, 100, 2)
    assert len(first["items"]) == 100
    assert (second["total"], second["page"], second["page_size"], second["pages"]) == (105, 2, 100, 2)
    assert len(second["items"]) == 5
    assert {item["id"] for item in first["items"]}.isdisjoint(item["id"] for item in second["items"])
    assert searched["total"] == 1
    assert [item["title"] for item in searched["items"]] == ["track-104"]

    assert client.get("/api/generations", params={"page": 0}).status_code == 422
    assert client.get("/api/generations", params={"page_size": 501}).status_code == 422


def test_source_playlist_search_is_paginated_over_the_full_catalog(client, media_root):
    for folder in ("Alpha one", "Alpha two", "Beta"):
        write_wav(media_root / folder / "song.wav")
    _sample(client, media_root)

    first = client.get("/api/source-playlists", params={"search": "alpha", "page_size": 1}).json()
    second = client.get("/api/source-playlists", params={"search": "alpha", "page": 2, "page_size": 1}).json()

    assert (first["total"], first["page"], first["page_size"], first["pages"]) == (2, 1, 1, 2)
    assert [item["original_name"] for item in first["items"]] == ["Alpha one"]
    assert [item["original_name"] for item in second["items"]] == ["Alpha two"]
    assert client.get("/api/source-playlists", params={"page": 0}).status_code == 422
    assert client.get("/api/source-playlists", params={"page_size": 501}).status_code == 422


def test_generation_type_rating_and_availability_filters_apply_before_paging(full_scan_enabled_client, media_root):
    rated = media_root / "2 Star" / "rated.wav"
    online = media_root / "Other" / "online.wav"
    offline = media_root / "Other" / "offline.wav"
    write_wav(rated)
    write_wav(online)
    write_wav(offline)
    root = full_scan_enabled_client.post("/api/library-roots", json={"display_name": "test", "path": str(media_root)}).json()
    assert full_scan_enabled_client.post("/api/scans", json={"library_root_id": root["id"], "mode": "full"}).status_code == 201

    catalog = full_scan_enabled_client.get("/api/generations", params={"page_size": 10}).json()["items"]
    rated_generation = next(item for item in catalog if item["title"] == "rated")
    updated = full_scan_enabled_client.patch(
        f"/api/generations/{rated_generation['id']}",
        json={"expected_revision": rated_generation["annotation_revision"], "personal_rating": 4},
    )
    assert updated.status_code == 200

    offline.unlink()
    assert full_scan_enabled_client.post("/api/scans", json={"library_root_id": root["id"], "mode": "full"}).status_code == 201

    by_type = full_scan_enabled_client.get("/api/generations", params={"type": 2}).json()
    by_rating = full_scan_enabled_client.get("/api/generations", params={"rating": 4}).json()
    online_only = full_scan_enabled_client.get("/api/generations", params={"availability": "online"}).json()
    offline_only = full_scan_enabled_client.get("/api/generations", params={"availability": "offline"}).json()

    assert [item["id"] for item in by_type["items"]] == [rated_generation["id"]]
    assert [item["id"] for item in by_rating["items"]] == [rated_generation["id"]]
    assert online_only["total"] == 2
    assert offline_only["total"] == 1
    assert [item["title"] for item in offline_only["items"]] == ["offline"]

    # User-owned type overrides define the effective type, so an explicit
    # removal must not remain in a full-catalog Type 2 result.
    removed = full_scan_enabled_client.patch(
        f"/api/generations/{rated_generation['id']}",
        json={"expected_revision": 1, "types": []},
    )
    assert removed.status_code == 200
    assert full_scan_enabled_client.get("/api/generations", params={"type": 2}).json()["total"] == 0
