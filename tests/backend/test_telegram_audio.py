from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from app.telegram_audio import (
    TELEGRAM_AUDIO_MAX_BYTES,
    TelegramAudioConversionError,
    TelegramAudioDisabledError,
    TelegramAudioPreparer,
    TelegramAudioSizeLimitError,
    TelegramAudioSource,
)


def _source(tmp_path: Path) -> TelegramAudioSource:
    path = tmp_path / "library" / "source.wav"
    path.parent.mkdir()
    path.write_bytes(b"original source bytes")
    observed = path.stat()
    return TelegramAudioSource(
        generation_id="gen-0001",
        asset_id="asset-0001",
        source_path=path,
        file_size=observed.st_size,
        mtime_ns=observed.st_mtime_ns,
        content_hash="f" * 64,
    )


def _preparer(tmp_path: Path, runner, *, enabled: bool = True) -> TelegramAudioPreparer:
    executable = tmp_path / "ffmpeg.exe"
    executable.write_bytes(b"test executable placeholder")
    return TelegramAudioPreparer(
        enabled=enabled,
        cache_dir=tmp_path / "data" / "telegram-audio",
        configured_ffmpeg_path=executable,
        runner=runner,
    )


def test_opt_in_gate_does_not_create_cache_or_invoke_converter(tmp_path: Path) -> None:
    calls: list[tuple[str, ...]] = []

    def runner(command, timeout):
        calls.append(tuple(command))
        return subprocess.CompletedProcess(command, 0)

    preparer = _preparer(tmp_path, runner, enabled=False)
    with pytest.raises(TelegramAudioDisabledError):
        preparer.prepare(_source(tmp_path))

    assert calls == []
    assert not preparer.cache_dir.exists()


def test_conversion_preserves_source_and_reuses_deterministic_cache(tmp_path: Path) -> None:
    calls: list[tuple[str, ...]] = []
    source = _source(tmp_path)
    original_bytes = source.source_path.read_bytes()
    original_stat = source.source_path.stat()

    def runner(command, timeout):
        calls.append(tuple(command))
        Path(command[-1]).write_bytes(b"derived mp3")
        return subprocess.CompletedProcess(command, 0)

    preparer = _preparer(tmp_path, runner)
    first = preparer.prepare(source)
    second = preparer.prepare(source)

    assert first.reused_cache is False
    assert second.reused_cache is True
    assert first.path == second.path
    assert first.path.parent == preparer.cache_dir
    assert first.path.suffix == ".mp3"
    assert len(calls) == 1
    assert source.source_path.read_bytes() == original_bytes
    assert source.source_path.stat().st_mtime_ns == original_stat.st_mtime_ns
    assert str(source.source_path) in calls[0]
    assert str(source.source_path) != calls[0][-1]


def test_failed_conversion_removes_partial_output(tmp_path: Path) -> None:
    source = _source(tmp_path)

    def runner(command, timeout):
        Path(command[-1]).write_bytes(b"partial")
        return subprocess.CompletedProcess(command, 1, stderr=b"conversion failed")

    preparer = _preparer(tmp_path, runner)
    with pytest.raises(TelegramAudioConversionError):
        preparer.prepare(source)

    assert list(preparer.cache_dir.glob("*.part.mp3")) == []
    assert list(preparer.cache_dir.glob("*.mp3")) == []


def test_oversize_conversion_is_not_published_and_is_cleaned_up(tmp_path: Path) -> None:
    source = _source(tmp_path)

    def runner(command, timeout):
        Path(command[-1]).write_bytes(b"x" * (TELEGRAM_AUDIO_MAX_BYTES + 1))
        return subprocess.CompletedProcess(command, 0)

    preparer = _preparer(tmp_path, runner)
    with pytest.raises(TelegramAudioSizeLimitError):
        preparer.prepare(source)

    assert list(preparer.cache_dir.glob("*.mp3")) == []


def test_cache_identity_changes_with_asset_evidence_not_title(tmp_path: Path) -> None:
    source = _source(tmp_path)
    calls: list[tuple[str, ...]] = []

    def runner(command, timeout):
        calls.append(tuple(command))
        Path(command[-1]).write_bytes(b"derived")
        return subprocess.CompletedProcess(command, 0)

    preparer = _preparer(tmp_path, runner)
    first = preparer.prepare(source)
    changed_asset = TelegramAudioSource(
        generation_id=source.generation_id,
        asset_id="asset-0002",
        source_path=source.source_path,
        file_size=source.file_size,
        mtime_ns=source.mtime_ns,
        content_hash=source.content_hash,
    )
    second = preparer.prepare(changed_asset)

    assert first.cache_key != second.cache_key
    assert len(calls) == 2
