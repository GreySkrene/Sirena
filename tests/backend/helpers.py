from __future__ import annotations

import struct
from pathlib import Path


def write_wav(path: Path, *, comment: str = "", frames: bytes = b"\0\0\0\0") -> None:
    """Minimal PCM WAV with optional RIFF INFO/ICMT data for scanner tests."""
    fmt = struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    chunks = [b"fmt " + struct.pack("<I", len(fmt)) + fmt]
    if comment:
        raw = comment.encode("utf-8") + b"\0"
        if len(raw) % 2:
            raw += b"\0"
        info = b"ICMT" + struct.pack("<I", len(raw.rstrip(b"\0")) + 1) + raw
        chunks.append(b"LIST" + struct.pack("<I", len(b"INFO" + info)) + b"INFO" + info)
    chunks.append(b"data" + struct.pack("<I", len(frames)) + frames)
    body = b"".join(chunks)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body)
