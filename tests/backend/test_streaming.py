from __future__ import annotations

from .helpers import write_wav
from .test_catalog import add_root, sample
from app.main import STREAM_CHUNK_BYTES, _stream_file_range


def test_range_streaming_and_unsatisfiable_range(client, media_root):
    write_wav(media_root / "Playlist" / "song.wav", frames=b"\x01\x02\x03\x04\x05\x06")
    root_id = add_root(client, media_root)
    sample(client, root_id)
    generation_id = client.get("/api/generations").json()["items"][0]["id"]
    partial = client.get(f"/api/generations/{generation_id}/stream", headers={"Range": "bytes=0-3"})
    assert partial.status_code == 206
    assert partial.headers["content-range"].startswith("bytes 0-3/")
    assert len(partial.content) == 4
    complete = client.get(f"/api/generations/{generation_id}/stream")
    open_ended = client.get(f"/api/generations/{generation_id}/stream", headers={"Range": "bytes=4-"})
    assert open_ended.status_code == 206
    assert open_ended.content == complete.content[4:]
    suffix = client.get(f"/api/generations/{generation_id}/stream", headers={"Range": "bytes=-5"})
    assert suffix.status_code == 206
    assert suffix.content == complete.content[-5:]
    clamped = client.get(f"/api/generations/{generation_id}/stream", headers={"Range": "bytes=1-999999"})
    assert clamped.status_code == 206
    assert clamped.content == complete.content[1:]
    invalid = client.get(f"/api/generations/{generation_id}/stream", headers={"Range": "bytes=999999-"})
    assert invalid.status_code == 416
    assert invalid.headers["content-range"].startswith("bytes */")


def test_stream_iterator_reads_in_bounded_chunks(monkeypatch, tmp_path):
    path = tmp_path / "large.wav"
    contents = b"x" * (STREAM_CHUNK_BYTES * 2 + 19)
    path.write_bytes(contents)
    original_open = type(path).open
    reads: list[int] = []

    class TrackingFile:
        def __init__(self, wrapped):
            self.wrapped = wrapped

        def __enter__(self):
            self.wrapped.__enter__()
            return self

        def __exit__(self, *args):
            return self.wrapped.__exit__(*args)

        def seek(self, *args):
            return self.wrapped.seek(*args)

        def read(self, amount=-1):
            reads.append(amount)
            return self.wrapped.read(amount)

    def tracked_open(path_object, *args, **kwargs):
        return TrackingFile(original_open(path_object, *args, **kwargs))

    monkeypatch.setattr(type(path), "open", tracked_open)
    assert b"".join(_stream_file_range(path, 0, len(contents))) == contents
    assert reads
    assert max(reads) <= STREAM_CHUNK_BYTES
