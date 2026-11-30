"""Small, read-only RIFF/WAVE parser for catalog evidence.

It intentionally reads headers/chunks with the standard library only.  It never
writes tags, normalizes files, or attempts to repair malformed media.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path


UUID_RE = re.compile(r"(?<![0-9a-f])([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?![0-9a-f])", re.I)
MAX_LIST_CHUNK_BYTES = 1 << 20


@dataclass(frozen=True)
class WavInfo:
    sample_rate: int | None = None
    channels: int | None = None
    bits_per_sample: int | None = None
    duration_ms: int | None = None
    comments: tuple[str, ...] = field(default_factory=tuple)
    suno_uuid: str | None = None


def _decode_text(data: bytes) -> str:
    return data.rstrip(b"\0").decode("utf-8", errors="replace").strip()


def parse_wav(path: Path) -> WavInfo:
    """Parse WAV technical data and INFO/ICMT comments without loading audio."""
    file_size = path.stat().st_size
    with path.open("rb") as media:
        header = media.read(12)
        if len(header) != 12 or header[:4] != b"RIFF" or header[8:] != b"WAVE":
            raise ValueError("not a RIFF/WAVE file")
        riff_size = struct.unpack("<I", header[4:8])[0]
        riff_end = riff_size + 8
        if riff_end < 12:
            raise ValueError("invalid RIFF size")
        if riff_end > file_size:
            raise ValueError("truncated RIFF data")

        channels = sample_rate = bits = block_align = None
        data_bytes = 0
        comments: list[str] = []
        while media.tell() < riff_end:
            if riff_end - media.tell() < 8:
                raise ValueError("truncated RIFF chunk header")
            chunk_header = media.read(8)
            if len(chunk_header) != 8:
                raise ValueError("truncated RIFF chunk header")
            chunk_id, size = struct.unpack("<4sI", chunk_header)
            payload_end = media.tell() + size
            padded_end = payload_end + (size % 2)
            if padded_end > riff_end:
                raise ValueError("truncated RIFF chunk data")
            if chunk_id == b"fmt ":
                fmt = media.read(min(size, 64))
                if size > len(fmt):
                    media.seek(size - len(fmt), 1)
                if len(fmt) < 16:
                    raise ValueError("truncated fmt chunk")
                _format, channels, sample_rate, _byte_rate, block_align, bits = struct.unpack("<HHIIHH", fmt[:16])
            elif chunk_id == b"data":
                data_bytes += size
                media.seek(size, 1)
            elif chunk_id == b"LIST":
                payload = media.read(size) if size <= MAX_LIST_CHUNK_BYTES else b""
                if size > MAX_LIST_CHUNK_BYTES:
                    media.seek(size, 1)
                if payload[:4] == b"INFO":
                    offset = 4
                    while offset < len(payload):
                        if offset + 8 > len(payload):
                            raise ValueError("truncated INFO subchunk header")
                        key, text_size = struct.unpack("<4sI", payload[offset : offset + 8])
                        offset += 8
                        if text_size > len(payload) - offset:
                            raise ValueError("truncated INFO subchunk data")
                        text = payload[offset : offset + text_size]
                        offset += text_size
                        if text_size % 2:
                            if offset >= len(payload):
                                raise ValueError("truncated INFO subchunk padding")
                            offset += 1
                        if key == b"ICMT":
                            comment = _decode_text(text)
                            if comment:
                                comments.append(comment)
            else:
                media.seek(size, 1)
            if size % 2:
                media.seek(1, 1)

    duration_ms = None
    if block_align and sample_rate and block_align > 0:
        duration_ms = round((data_bytes / block_align / sample_rate) * 1000)
    joined = "\n".join(comments)
    found = UUID_RE.search(joined)
    return WavInfo(sample_rate=sample_rate, channels=channels, bits_per_sample=bits, duration_ms=duration_ms, comments=tuple(comments), suno_uuid=found.group(1).lower() if found else None)
