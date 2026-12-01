from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.wav import parse_wav


DEMO_ROOT = Path(__file__).resolve().parents[2] / "examples" / "demo-library"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def test_demo_manifest_matches_full_quality_audio() -> None:
    manifest = json.loads((DEMO_ROOT / "manifest.json").read_text(encoding="utf-8"))
    tracks = manifest["tracks"]
    expected_files: set[Path] = set()

    assert len(tracks) == 5
    for track in tracks:
        path = DEMO_ROOT / track["filename"]
        expected_files.add(path.resolve())
        assert path.is_file()
        assert _sha256(path) == track["sha256"]

        audio = parse_wav(path)
        assert (audio.channels, audio.sample_rate, audio.bits_per_sample) == (2, 48_000, 16)
        assert audio.duration_ms is not None
        assert abs(audio.duration_ms / 1000 - track["duration_seconds"]) <= 0.001
        assert audio.suno_uuid is not None
        assert track["source_url"] == f"https://suno.com/song/{audio.suno_uuid}"

    actual_files = {path.resolve() for path in (DEMO_ROOT / "Test - Examples").glob("*.wav")}
    assert actual_files == expected_files
