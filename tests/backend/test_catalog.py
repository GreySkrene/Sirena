from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from app.reporting import write_scan_report
from app.scanner import choose_sample

from .helpers import write_wav


def add_root(client, root: Path) -> str:
    response = client.post("/api/library-roots", json={"display_name": "test", "path": str(root)})
    assert response.status_code == 201
    return response.json()["id"]


def sample(client, root_id: str, *, limit: int = 50, seed: str = "phase-0"):
    response = client.post(
        "/api/scans",
        json={"library_root_id": root_id, "mode": "sample", "sample_limit": limit, "selector_seed": seed},
    )
    assert response.status_code == 201
    assert response.json()["status"] == "completed"
    return response.json()


def full_scan(client, root_id: str):
    response = client.post("/api/scans", json={"library_root_id": root_id, "mode": "full"})
    assert response.status_code == 201
    assert response.json()["status"] == "completed"
    return response.json()


def test_uuid_is_identity_but_filename_is_not(client, media_root):
    uuid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    write_wav(media_root / "0 Star" / "first.wav", comment=f"Suno id {uuid}")
    write_wav(media_root / "Other" / "first.wav", comment="")
    root_id = add_root(client, media_root)
    sample(client, root_id)
    generations = client.get("/api/generations").json()["items"]
    assert len(generations) == 2
    identified = next(item for item in generations if item["suno_uuid"] == uuid)
    assert identified["personal_rating"] is None


def test_scan_is_idempotent_and_sample_does_not_mark_unseen_offline(client, media_root):
    write_wav(media_root / "A" / "one.wav")
    write_wav(media_root / "B" / "two.wav")
    root_id = add_root(client, media_root)
    sample(client, root_id)
    sample(client, root_id)
    assert len(client.get("/api/generations").json()["items"]) == 2


def test_sample_selector_is_deterministic_and_spans_top_level_folders(media_root):
    paths = []
    for folder in ("Ambient", "Favorites", "Road Trip", "Work"):
        for index in range(3):
            path = media_root / folder / f"track-{index}.wav"
            write_wav(path)
            paths.append(path)

    first = choose_sample("fixed-root", list(reversed(paths)), media_root, limit=5, seed="proof-seed")
    second = choose_sample("fixed-root", paths, media_root, limit=5, seed="proof-seed")

    assert first == second
    assert len(first) == 5
    folders = {path.relative_to(media_root).parts[0] for path in first}
    assert folders == {"Ambient", "Favorites", "Road Trip", "Work"}


def test_stratified_sample_is_idempotent_and_records_a_review_manifest(client, media_root):
    for folder in ("Ambient", "Favorites", "Road Trip"):
        for index in range(3):
            write_wav(media_root / folder / f"track-{index}.wav")
    root_id = add_root(client, media_root)

    first = sample(client, root_id, limit=5, seed="proof-seed")
    second = sample(client, root_id, limit=5, seed="proof-seed")

    first_report = first["report"]
    second_report = second["report"]
    assert first_report["selector"]["strategy"] == "top_level_folder_round_robin"
    assert first_report["selector"]["selected_folder_count"] == 3
    assert first_report["selection_manifest"] == second_report["selection_manifest"]
    assert first_report["selection_manifest_sha256"] == second_report["selection_manifest_sha256"]
    assert all(entry["unchanged"] is True for entry in first_report["selection_manifest"])
    assert len(client.get("/api/generations").json()["items"]) == 5


def test_sample_report_artifact_is_written_under_a_project_data_reports_directory(tmp_path):
    report_dir = tmp_path / "data" / "reports"
    scan = SimpleNamespace(
        id="sample-proof",
        library_root_id="root-1",
        mode="sample",
        status="completed",
        selector_seed="proof-seed",
        sample_limit=3,
        started_at=datetime(2026, 10, 13, tzinfo=timezone.utc),
        finished_at=datetime(2026, 10, 13, 0, 1, tzinfo=timezone.utc),
        error=None,
        report={
            "selection_manifest": [
                {
                    "relative_path": "Favorites/one.wav",
                    "before": {"size": 32, "mtime_ns": 1},
                    "after": {"size": 32, "mtime_ns": 1},
                    "unchanged": True,
                }
            ]
        },
    )

    artifact = write_scan_report(scan, report_dir)
    assert artifact == report_dir / "sample-scan-sample-proof.json"
    persisted = json.loads(artifact.read_text(encoding="utf-8"))
    assert persisted["scan"]["mode"] == "sample"
    assert persisted["report"]["selection_manifest"][0]["relative_path"] == "Favorites/one.wav"
    # Writing the same completed scan again is safe and leaves one deterministic artifact.
    assert write_scan_report(scan, report_dir) == artifact


def test_full_scan_is_rejected_by_default_before_scanner_work(client, media_root, monkeypatch):
    root_id = add_root(client, media_root)
    invoked = False

    def scanner_must_not_run(*args, **kwargs):
        nonlocal invoked
        invoked = True
        raise AssertionError("a disabled full scan must not invoke the scanner")

    monkeypatch.setattr("app.main.scan_library", scanner_must_not_run)
    response = client.post("/api/scans", json={"library_root_id": root_id, "mode": "full"})

    assert response.status_code == 403
    assert response.json()["detail"] == "full-library scans are disabled; set SIRENA_ALLOW_FULL_SCAN=true to enable them"
    assert invoked is False


def test_sample_scan_remains_available_without_full_scan_opt_in(client, media_root):
    write_wav(media_root / "Playlist" / "song.wav")
    root_id = add_root(client, media_root)

    scan = sample(client, root_id)

    assert scan["status"] == "completed"
    assert len(client.get("/api/generations").json()["items"]) == 1


def test_repeated_full_scan_keeps_observed_assets_available(full_scan_enabled_client, media_root):
    write_wav(media_root / "Playlist" / "song.wav")
    root_id = add_root(full_scan_enabled_client, media_root)
    full_scan(full_scan_enabled_client, root_id)
    full_scan(full_scan_enabled_client, root_id)
    generation = full_scan_enabled_client.get("/api/generations").json()["items"][0]
    assert generation["available"] is True
    response = full_scan_enabled_client.get(f"/api/generations/{generation['id']}/stream")
    assert response.status_code == 200


def test_changed_uuid_at_existing_path_is_recorded_without_relinking(full_scan_enabled_client, media_root):
    old_uuid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    new_uuid = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    path = media_root / "5 Star" / "song.wav"
    write_wav(path, comment=f"Suno id {old_uuid}")
    root_id = add_root(full_scan_enabled_client, media_root)
    full_scan(full_scan_enabled_client, root_id)

    write_wav(path, comment=f"Suno id {new_uuid}", frames=b"\x01\x02\x03\x04\x05\x06")
    scan = full_scan(full_scan_enabled_client, root_id)

    assert scan["report"]["counts"]["identity_conflicts"] == 1
    generations = full_scan_enabled_client.get("/api/generations").json()["items"]
    assert [generation["suno_uuid"] for generation in generations] == [old_uuid]
    detail = full_scan_enabled_client.get(f"/api/generations/{generations[0]['id']}").json()
    assert detail["assets"][0]["available"] is False
    # The historical membership remains intact; the conflicting observation did
    # not become new membership or type/evidence for the old generation.
    assert full_scan_enabled_client.get("/api/source-playlists").json()["items"][0]["asset_count"] == 1


def test_type_seed_and_playlist_membership_preserve_source(client, media_root):
    write_wav(media_root / "5 Star" / "fav.wav")
    root_id = add_root(client, media_root)
    sample(client, root_id)
    playlists = client.get("/api/source-playlists").json()["items"]
    assert len(playlists) == 1
    assert playlists[0]["original_name"] == "5 Star"
    assert playlists[0]["is_type_seed"] == 5
    assert playlists[0]["asset_count"] == 1
    generation = client.get("/api/generations").json()["items"][0]
    assert generation["personal_rating"] is None
    assert generation["types"] == [5]


def test_scan_never_mutates_media(client, media_root):
    path = media_root / "Playlist" / "song.wav"
    write_wav(path, comment="unmodified")
    original = path.read_bytes()
    root_id = add_root(client, media_root)
    sample(client, root_id)
    assert path.read_bytes() == original


def test_invalid_scan_mode_is_rejected_as_request_validation(client, media_root):
    root_id = add_root(client, media_root)
    response = client.post("/api/scans", json={"library_root_id": root_id, "mode": "bogus"})
    assert response.status_code == 422


def test_unavailable_root_records_a_failed_scan_without_partial_catalog(full_scan_enabled_client, tmp_path):
    missing_root = tmp_path / "not-mounted"
    root_id = add_root(full_scan_enabled_client, missing_root)
    response = full_scan_enabled_client.post("/api/scans", json={"library_root_id": root_id, "mode": "full"})
    assert response.status_code == 201
    scan = response.json()
    assert scan["status"] == "failed"
    assert "configured root is unavailable" in scan["error"]
    assert full_scan_enabled_client.get(f"/api/scans/{scan['id']}").json()["status"] == "failed"
    empty = full_scan_enabled_client.get("/api/generations").json()
    assert empty["items"] == []
    assert empty["total"] == 0


def test_generation_list_contract_playlist_filter_and_search(full_scan_enabled_client, media_root):
    shared_uuid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    write_wav(media_root / "Favorites" / "night-drive.wav", comment=f"Suno id {shared_uuid}", frames=b"\0" * 16000)
    write_wav(media_root / "Road Trip" / "copy.wav", comment=f"Suno id {shared_uuid}", frames=b"\0" * 16000)
    write_wav(media_root / "Other" / "daylight.wav")
    root_id = add_root(full_scan_enabled_client, media_root)
    full_scan(full_scan_enabled_client, root_id)

    playlists = full_scan_enabled_client.get("/api/source-playlists").json()["items"]
    favorites = next(item for item in playlists if item["original_name"] == "Favorites")
    assert favorites["asset_count"] == 1
    assert favorites["generation_count"] == 1

    filtered = full_scan_enabled_client.get("/api/generations", params={"playlist_id": favorites["id"]}).json()["items"]
    assert len(filtered) == 1
    generation = filtered[0]
    assert generation["suno_uuid"] == shared_uuid
    assert generation["available"] is True
    assert generation["availability"] == "online"
    assert generation["duration_ms"] == 1000
    assert generation["source_playlist_names"] == ["Favorites", "Road Trip"]

    assert [item["title"] for item in full_scan_enabled_client.get("/api/generations", params={"search": "daylight"}).json()["items"]] == ["daylight"]
    empty_search = full_scan_enabled_client.get("/api/generations", params={"search": "definitely absent"}).json()
    assert empty_search["items"] == []
    assert empty_search["total"] == 0


def test_generation_list_defaults_to_a_bounded_page(full_scan_enabled_client, media_root):
    for index in range(105):
        write_wav(media_root / "Large" / f"track-{index:03}.wav")
    root_id = add_root(full_scan_enabled_client, media_root)
    full_scan(full_scan_enabled_client, root_id)
    page = full_scan_enabled_client.get("/api/generations").json()
    assert len(page["items"]) == 100
    assert page["total"] == 105
    assert page["pages"] == 2
