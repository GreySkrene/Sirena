from __future__ import annotations

import struct

import pytest

from app.wav import MAX_LIST_CHUNK_BYTES, parse_wav


def _wave_bytes(*chunks: bytes) -> bytes:
    body = b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body


def _chunk(chunk_id: bytes, payload: bytes) -> bytes:
    return chunk_id + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) % 2 else b"")


def test_parse_wav_rejects_data_chunk_that_exceeds_declared_riff(tmp_path):
    fmt = struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    # The RIFF boundary ends after four actual data bytes, but the data header
    # claims one hundred.  Duration must not be computed from that false size.
    malformed = _chunk(b"fmt ", fmt) + b"data" + struct.pack("<I", 100) + b"\0\0\0\0"
    path = tmp_path / "truncated-data.wav"
    path.write_bytes(b"RIFF" + struct.pack("<I", len(malformed) + 4) + b"WAVE" + malformed)

    with pytest.raises(ValueError, match="truncated RIFF chunk data"):
        parse_wav(path)


def test_parse_wav_skips_oversized_list_without_loading_or_indexing_it(tmp_path):
    fmt = struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    comment = b"Suno id aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" + b"x" * MAX_LIST_CHUNK_BYTES
    info = b"INFO" + b"ICMT" + struct.pack("<I", len(comment)) + comment
    path = tmp_path / "large-list.wav"
    path.write_bytes(_wave_bytes(_chunk(b"fmt ", fmt), _chunk(b"LIST", info), _chunk(b"data", b"\0\0")))

    parsed = parse_wav(path)
    assert parsed.comments == ()
    assert parsed.suno_uuid is None
