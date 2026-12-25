"""Storyboard generation on real encoded clips, plus its geometry and source stream."""

from __future__ import annotations

import io

import av
import numpy as np
import pytest
from PIL import Image

from backend.modules.object_storage.base import ObjectStorageError
from backend.modules.video_storyboards.generate import StoryboardUnavailable, generate_storyboard
from backend.modules.video_storyboards.layout import (
    MAX_TILES,
    even_round,
    overview_indices,
    public_payload,
    sheet_range,
    tile_cell,
    tile_size,
)
from backend.modules.video_storyboards.source_stream import RangeReaderStream

FPS = 30


class _BytesReader:
    """The range-reader protocol over bytes, recording every range fetched."""

    def __init__(self, data: bytes, fail_at: int | None = None) -> None:
        self.data = data
        self.size = len(data)
        self.downloaded_bytes = 0
        self.reads: list[tuple[int, int]] = []
        self.fail_at = fail_at

    def read(self, offset: int, length: int) -> bytes:
        if offset + length > self.size:
            raise ObjectStorageError("byte range exceeds object size")
        if self.fail_at is not None and offset <= self.fail_at < offset + length:
            raise ObjectStorageError("storage went away")
        self.reads.append((offset, length))
        self.downloaded_bytes += length
        return self.data[offset : offset + length]


def _clip(
    seconds: float,
    *,
    gop: int,
    width: int = 64,
    height: int = 36,
    container: str = "mov",
    rotation: int | None = None,
) -> bytes:
    """Encode a synthetic clip whose frame n is filled with gray level n % 256."""
    out = io.BytesIO()
    with av.open(out, mode="w", format=container) as muxer:
        stream = muxer.add_stream("libx264", rate=FPS)
        stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
        stream.codec_context.gop_size = gop
        stream.codec_context.options = {"keyint_min": str(gop), "sc_threshold": "0", "bf": "0"}
        if rotation is not None:
            stream.set_display_rotation(rotation)
        for index in range(int(seconds * FPS)):
            pixels = np.zeros((height, width, 3), dtype=np.uint8)
            pixels[:, : width // 2] = (255, 0, 0)  # left half red marks orientation
            pixels[:, width // 2 :] = index % 256
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
            frame.pts = index
            for packet in stream.encode(frame):
                muxer.mux(packet)
        for packet in stream.encode(None):
            muxer.mux(packet)
    return out.getvalue()


def _generate(data: bytes) -> tuple[dict, bytes]:
    packed = io.BytesIO()
    manifest = generate_storyboard(RangeReaderStream(_BytesReader(data)), packed)
    return manifest, packed.getvalue()


def _sheet(manifest: dict, packed: bytes, sheet: int) -> Image.Image:
    span = sheet_range(manifest, sheet)
    assert span is not None
    offset, length = span
    image = Image.open(io.BytesIO(packed[offset : offset + length]))
    image.load()
    return image


def test_tile_size_rounds_to_an_even_height() -> None:
    assert tile_size(1920, 1080) == (240, 136)
    assert tile_size(1280, 720) == (240, 136)
    assert tile_size(1080, 1920) == (240, 426)


def test_tile_size_is_bounded_for_crafted_picture_sizes() -> None:
    # An uploaded file declares its own size; a sheet must stay small anyway.
    assert tile_size(2, 65000) == (240, 960)
    assert tile_size(65000, 2) == (240, 60)
    assert tile_size(640, 480) == (240, 180)
    assert even_round(0.4) == 2
    with pytest.raises(ValueError):
        tile_size(0, 10)


def test_tile_cells_and_overview_selection() -> None:
    assert tile_cell(0) == (0, 0, 0)
    assert tile_cell(9) == (0, 9, 0)
    assert tile_cell(10) == (0, 0, 1)
    assert tile_cell(99) == (0, 9, 9)
    assert tile_cell(100) == (1, 0, 0)
    assert tile_cell(1234) == (12, 4, 3)
    assert overview_indices(3) == [0, 1, 2]
    assert overview_indices(100) == list(range(100))
    spread = overview_indices(3600)
    assert len(spread) == 100 and spread[0] == 0 and spread[-1] == 3599
    assert spread == sorted(set(spread))
    assert len(overview_indices(MAX_TILES)) == 100


def test_keyframe_clip_gets_one_tile_per_keyframe() -> None:
    data = _clip(6, gop=FPS)

    manifest, packed = _generate(data)

    assert manifest["times"] == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
    assert (manifest["tile_width"], manifest["tile_height"]) == (240, 136)
    assert (manifest["columns"], manifest["rows"], manifest["version"]) == (10, 10, 1)
    assert manifest["sheet_count"] == 1
    assert manifest["overview"] == [0, 1, 2, 3, 4, 5]
    assert len(manifest["sheets"]) == 2
    fine = _sheet(manifest, packed, 0)
    assert fine.format == "JPEG" and fine.size == (2400, 136)
    overview = _sheet(manifest, packed, 1)
    assert overview.size == (2400, 136)
    # Tile 3 is frame 90: its right half is gray 90 and its left half red.
    right = fine.getpixel((3 * 240 + 180, 68))
    assert all(abs(channel - 90) < 12 for channel in right)
    left = fine.getpixel((3 * 240 + 40, 68))
    assert left[0] > 200 and left[1] < 60
    assert sheet_range(manifest, 2) is None
    payload = public_payload(manifest)
    assert "sheets" not in payload and payload["status"] == "ready"


def test_many_tiles_span_several_sheets_and_the_overview_spreads() -> None:
    # 250 keyframes, one every 2 frames.
    data = _clip(250 * 2 / FPS, gop=2, width=32, height=18)

    manifest, packed = _generate(data)

    assert len(manifest["times"]) == 250
    assert manifest["times"] == sorted(manifest["times"])
    assert manifest["sheet_count"] == 3
    assert _sheet(manifest, packed, 0).size == (2400, 1360)
    assert _sheet(manifest, packed, 2).size == (2400, 136 * 5)
    assert manifest["overview"] == overview_indices(250)
    overview = _sheet(manifest, packed, 3)
    assert overview.size == (2400, 1360)
    # Overview tile k is fine tile overview[k]: same gray level.
    fine_index = manifest["overview"][57]
    sheet, column, row = tile_cell(fine_index)
    fine_pixel = _sheet(manifest, packed, sheet).getpixel((column * 240 + 180, row * 136 + 68))
    overview_pixel = overview.getpixel((7 * 240 + 180, 5 * 136 + 68))
    assert all(abs(a - b) < 12 for a, b in zip(fine_pixel, overview_pixel, strict=True))


def test_sparse_keyframes_are_filled_every_two_seconds() -> None:
    data = _clip(12, gop=10 * FPS)

    manifest, _ = _generate(data)

    assert manifest["times"] == [0.0, 2.0, 4.0, 6.0, 8.0, 10.0]


def test_quarter_turn_rotation_swaps_the_tile() -> None:
    data = _clip(2, gop=FPS, width=64, height=36, container="mp4", rotation=-90)

    manifest, packed = _generate(data)

    assert (manifest["tile_width"], manifest["tile_height"]) == (240, 426)
    sheet = _sheet(manifest, packed, 0)
    # Rotated a quarter turn clockwise, the red left half becomes the top.
    top = sheet.getpixel((120, 40))
    bottom = sheet.getpixel((120, 400))
    assert top[0] > 200 and top[1] < 60
    assert bottom[0] < 60


def test_a_non_video_is_unavailable() -> None:
    with pytest.raises(StoryboardUnavailable):
        _generate(b"not a video at all" * 100)


def test_a_storage_failure_is_not_reported_as_unavailable() -> None:
    data = _clip(6, gop=FPS)
    reader = _BytesReader(data, fail_at=len(data) // 2)

    with pytest.raises(ObjectStorageError):
        generate_storyboard(RangeReaderStream(reader, read_ahead=1024), io.BytesIO())


def test_range_stream_reads_across_buffer_boundaries() -> None:
    data = bytes(range(256)) * 40
    reader = _BytesReader(data)
    stream = RangeReaderStream(reader, read_ahead=1000)

    assert stream.read(10) == data[:10]
    assert stream.read(2500) == data[10:2510]
    assert stream.tell() == 2510
    assert stream.seek(-5, io.SEEK_END) == len(data) - 5
    assert stream.read(100) == data[-5:]
    assert stream.read(10) == b""
    assert stream.seek(995) == 995
    assert stream.read(10) == data[995:1005]
    stream.seek(-3, io.SEEK_CUR)
    assert stream.read(3) == data[1002:1005]
    assert stream.seekable() and stream.readable()
    assert all(offset + length <= len(data) for offset, length in reader.reads)
    with pytest.raises(ValueError):
        stream.seek(-1)


def test_range_stream_buffers_sequential_reads() -> None:
    data = bytes(5000)
    reader = _BytesReader(data)
    stream = RangeReaderStream(reader, read_ahead=2048)

    while stream.read(100):
        pass

    assert reader.reads == [(0, 2048), (2048, 2048), (4096, 904)]
