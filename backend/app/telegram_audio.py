"""Opt-in, non-mutating audio preparation for future Telegram attachments.

The module deliberately has no Telegram API or database dependency.  It makes
one derived MP3 in Sirena's project-local data directory, then a caller may
choose whether to upload that file.  Source-library files are always opened by
FFmpeg as inputs and are never named as outputs.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import os
import shutil
import subprocess
import threading
from typing import Callable, Sequence
from uuid import uuid4


# Telegram's documented Bot API attachment limit is 50 MB.  Use decimal bytes
# so the produced file remains under the limit even where services interpret MB
# rather than MiB.
TELEGRAM_AUDIO_MAX_BYTES = 50_000_000


class TelegramAudioError(RuntimeError):
    """Base class for safe, actionable attachment-preparation failures."""


class TelegramAudioDisabledError(TelegramAudioError):
    pass


class TelegramAudioConverterUnavailableError(TelegramAudioError):
    pass


class TelegramAudioSourceChangedError(TelegramAudioError):
    pass


class TelegramAudioConversionError(TelegramAudioError):
    pass


class TelegramAudioSizeLimitError(TelegramAudioError):
    pass


@dataclass(frozen=True)
class TelegramAudioSource:
    """Immutable catalog identity and observed source snapshot for one asset."""

    generation_id: str
    asset_id: str
    source_path: Path
    file_size: int
    mtime_ns: int
    content_hash: str | None


@dataclass(frozen=True)
class PreparedTelegramAudio:
    """A derived, upload-ready MP3.  Its path is never a source-library path."""

    cache_key: str
    path: Path
    size_bytes: int
    reused_cache: bool


Runner = Callable[[Sequence[str], float], subprocess.CompletedProcess[bytes]]
PathLookup = Callable[[str], str | None]


def _run_ffmpeg(command: Sequence[str], timeout_seconds: float) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        command,
        check=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=timeout_seconds,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


class TelegramAudioPreparer:
    """Create and reuse safe derived MP3s from read-only catalog assets.

    The converter is an explicitly configured FFmpeg binary, the project-pinned
    ``imageio-ffmpeg`` wheel executable, or a binary found on PATH. Nothing is
    downloaded at runtime.
    """

    def __init__(
        self,
        *,
        enabled: bool,
        cache_dir: Path,
        configured_ffmpeg_path: Path | None = None,
        bitrate_kbps: int = 192,
        timeout_seconds: int = 180,
        runner: Runner = _run_ffmpeg,
        path_lookup: PathLookup = shutil.which,
    ) -> None:
        if not 64 <= bitrate_kbps <= 320:
            raise ValueError("Telegram audio bitrate must be between 64 and 320 kbps")
        if not 30 <= timeout_seconds <= 600:
            raise ValueError("Telegram audio conversion timeout must be between 30 and 600 seconds")
        self.enabled = enabled
        self.cache_dir = cache_dir
        self.configured_ffmpeg_path = configured_ffmpeg_path
        self.bitrate_kbps = bitrate_kbps
        self.timeout_seconds = timeout_seconds
        self._runner = runner
        self._path_lookup = path_lookup
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    @classmethod
    def from_settings(cls, settings: object) -> "TelegramAudioPreparer":
        """Build from ``app.config.Settings`` without importing configuration."""
        return cls(
            enabled=bool(getattr(settings, "telegram_audio_upload_enabled")),
            cache_dir=Path(getattr(settings, "resolved_telegram_audio_cache_dir")),
            configured_ffmpeg_path=getattr(settings, "telegram_audio_ffmpeg_path"),
            bitrate_kbps=int(getattr(settings, "telegram_audio_bitrate_kbps")),
            timeout_seconds=int(getattr(settings, "telegram_audio_conversion_timeout_seconds")),
        )

    def prepare(self, source: TelegramAudioSource) -> PreparedTelegramAudio:
        """Return a cached or newly derived MP3, without ever altering source."""
        if not self.enabled:
            raise TelegramAudioDisabledError(
                "Telegram audio uploads are disabled; set SIRENA_TELEGRAM_AUDIO_UPLOAD_ENABLED=true to opt in."
            )
        self._assert_source_snapshot(source)
        key = self._cache_key(source)
        output = self.cache_dir / f"{key}.mp3"
        cached = self._valid_cached_file(output)
        if cached is not None:
            return PreparedTelegramAudio(key, output, cached, reused_cache=True)

        lock = self._lock_for(key)
        with lock:
            # Another in-process caller may have completed conversion while we
            # waited.  Recheck before invoking FFmpeg.
            self._assert_source_snapshot(source)
            cached = self._valid_cached_file(output)
            if cached is not None:
                return PreparedTelegramAudio(key, output, cached, reused_cache=True)
            return self._convert(source, key, output)

    def _lock_for(self, key: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(key, threading.Lock())

    def _cache_key(self, source: TelegramAudioSource) -> str:
        # Identity uses stable IDs plus source evidence, never title or a
        # display name.  The encoder settings are included because they change
        # the binary output and Telegram upload size.
        evidence = source.content_hash or f"size:{source.file_size};mtime:{source.mtime_ns}"
        material = "\x1f".join((
            "telegram-audio-v1", source.generation_id, source.asset_id,
            evidence, "mp3", f"{self.bitrate_kbps}k",
        ))
        return sha256(material.encode("utf-8")).hexdigest()

    @staticmethod
    def _assert_source_snapshot(source: TelegramAudioSource) -> None:
        try:
            observed = source.source_path.stat()
        except OSError as error:
            raise TelegramAudioSourceChangedError("The catalog source is no longer available for Telegram conversion.") from error
        if not source.source_path.is_file() or observed.st_size != source.file_size or observed.st_mtime_ns != source.mtime_ns:
            raise TelegramAudioSourceChangedError(
                "The catalog source changed since its last scan; rescan before preparing Telegram audio."
            )

    @staticmethod
    def _valid_cached_file(path: Path) -> int | None:
        try:
            size = path.stat().st_size
        except OSError:
            return None
        if 0 < size <= TELEGRAM_AUDIO_MAX_BYTES:
            return size
        # An interrupted or now-invalid output is safe to remove: it is derived
        # cache data under the project directory, never source media.
        try:
            path.unlink()
        except OSError:
            pass
        return None

    def _resolve_ffmpeg(self) -> str:
        if self.configured_ffmpeg_path is not None:
            candidate = self.configured_ffmpeg_path
            if candidate.is_file():
                return str(candidate)
            raise TelegramAudioConverterUnavailableError(
                "Configured Telegram FFmpeg executable was not found."
            )
        # The normal Sirena repair/install workflow installs imageio-ffmpeg's
        # platform wheel. Its executable is versioned with the Python lockfile,
        # source builds are checksum-pinned by that upstream project, and no
        # download occurs while the server is running.
        try:
            import imageio_ffmpeg

            bundled = Path(imageio_ffmpeg.get_ffmpeg_exe())
            if bundled.is_file():
                return str(bundled)
        except (ImportError, OSError, RuntimeError):
            pass
        discovered = self._path_lookup("ffmpeg")
        if discovered:
            return discovered
        raise TelegramAudioConverterUnavailableError(
            "FFmpeg is not configured, bundled, or available on PATH; Sirena will not download it at runtime."
        )

    def _convert(self, source: TelegramAudioSource, key: str, output: Path) -> PreparedTelegramAudio:
        ffmpeg = self._resolve_ffmpeg()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.cache_dir / f".{key}.{uuid4().hex}.part.mp3"
        command = (
            ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(source.source_path),
            "-map_metadata", "-1", "-vn", "-codec:a", "libmp3lame",
            "-b:a", f"{self.bitrate_kbps}k", "-f", "mp3", str(temporary),
        )
        try:
            result = self._runner(command, self.timeout_seconds)
            if result.returncode != 0:
                raise TelegramAudioConversionError("FFmpeg could not prepare an MP3 for Telegram.")
            try:
                size = temporary.stat().st_size
            except OSError as error:
                raise TelegramAudioConversionError("FFmpeg reported success but produced no MP3.") from error
            if not 0 < size <= TELEGRAM_AUDIO_MAX_BYTES:
                raise TelegramAudioSizeLimitError(
                    "The converted MP3 is larger than Telegram's 50 MB attachment limit."
                )
            # Recheck immediately before publish: a concurrent external change
            # never lets a stale source become a trustworthy attachment.
            self._assert_source_snapshot(source)
            try:
                os.replace(temporary, output)
            except OSError:
                # A separate process may have populated the same cache key.
                # Use that valid immutable cache result rather than overwrite.
                cached = self._valid_cached_file(output)
                if cached is None:
                    raise
                return PreparedTelegramAudio(key, output, cached, reused_cache=True)
            return PreparedTelegramAudio(key, output, size, reused_cache=False)
        except subprocess.TimeoutExpired as error:
            raise TelegramAudioConversionError("FFmpeg timed out while preparing Telegram audio.") from error
        finally:
            # Conversion failures and unsuccessful races leave no partial
            # attachment behind.  The completed cache file is only the atomic
            # final ``output`` path.
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass
