"""Decode a video's keyframes into a packed storyboard.

The fast path decodes keyframes only (``skip_frame = NONKEY``): a game film
with a keyframe every 2 s yields one tile per keyframe without decoding the
59 frames between them. A group of pictures longer than
``SPARSE_KEYFRAME_SECONDS`` is decoded in full instead, and filled with a tile
every ``FILL_INTERVAL_SECONDS``, so a screen recording with one keyframe a
minute still scrubs. Only the packets since the last keyframe are buffered to
make that switch, which bounds memory to a few seconds of compressed video.

Tile times are in the video's own presentation clock, measured from the video
stream's start, which is the clock a browser's ``currentTime`` reports.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import IO, Any

import av
from av.container import InputContainer
from av.packet import Packet
from av.video.codeccontext import VideoCodecContext
from av.video.frame import VideoFrame
from av.video.stream import VideoStream
from PIL import Image

from backend.modules.video_storyboards.layout import (
    FILL_INTERVAL_SECONDS,
    MAX_TILES,
    SPARSE_KEYFRAME_SECONDS,
    tile_size,
)
from backend.modules.video_storyboards.sheets import SheetWriter

logger = logging.getLogger(__name__)

_QUARTER_TURNS = {
    1: Image.Transpose.ROTATE_90,
    2: Image.Transpose.ROTATE_180,
    3: Image.Transpose.ROTATE_270,
}


class StoryboardUnavailable(Exception):
    """The source is not a decodable video; generating again cannot help."""


def generate_storyboard(source: io.RawIOBase, out: IO[bytes]) -> dict[str, Any]:
    """Write every sheet of ``source``'s storyboard to ``out``; return its manifest.

    ``out`` must be readable and seekable: the overview sheet is cropped from
    the fine sheets already written to it.
    """
    try:
        container = av.open(source, mode="r")
    except av.FFmpegError as exc:
        raise StoryboardUnavailable("the file is not a readable media container") from exc
    with container:
        if not container.streams.video:
            raise StoryboardUnavailable("the file has no video stream")
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"
        stream.codec_context.skip_frame = "NONKEY"
        origin = float(stream.start_time * stream.time_base) if stream.start_time else 0.0
        spacing = min_tile_spacing(container, stream)
        decoder = _GopDecoder(stream.codec_context)
        writer: SheetWriter | None = None
        geometry: _Geometry | None = None
        last_time: float | None = None
        try:
            for frame in decoder.frames(container, stream):
                if frame.time is None:
                    continue
                time = round(max(0.0, frame.time - origin), 3)
                if not _keep(time, last_time, spacing, frame.key_frame):
                    continue
                if geometry is None:
                    geometry = _Geometry.of(frame, _pixel_aspect(stream))
                    writer = SheetWriter(out, geometry.tile_width, geometry.tile_height)
                assert writer is not None
                writer.add(time, geometry.thumbnail(frame))
                last_time = time
                if writer.count % MAX_TILES == 0:
                    # Only reached when the container misreported its duration:
                    # halve the tile rate rather than drop the tail.
                    spacing = max(2 * spacing, FILL_INTERVAL_SECONDS)
        except av.FFmpegError as exc:
            raise StoryboardUnavailable("the video could not be demuxed") from exc
    if decoder.damaged_packets:
        logger.warning("Storyboard skipped %d undecodable packets", decoder.damaged_packets)
    if writer is None:
        raise StoryboardUnavailable("the video has no decodable frames")
    return writer.finish()


def min_tile_spacing(container: InputContainer, stream: VideoStream) -> float:
    """Seconds between tiles that keeps a video of this length within ``MAX_TILES``."""
    if stream.duration:
        duration = float(stream.duration * stream.time_base)
    elif container.duration:
        duration = container.duration / av.time_base
    else:
        return 0.0
    return duration / MAX_TILES


def _keep(time: float, last: float | None, spacing: float, key_frame: bool) -> bool:
    if last is None:
        return True
    gap = time - last
    if gap <= 0 or gap < spacing:
        return False
    return key_frame or gap >= FILL_INTERVAL_SECONDS


class _GopDecoder:
    """Keyframes only, switching to a full decode for each sparse group of pictures."""

    def __init__(self, context: VideoCodecContext) -> None:
        self._context = context
        self.damaged_packets = 0

    def frames(self, container: InputContainer, stream: VideoStream) -> Iterator[VideoFrame]:
        full = False
        gop: list[Packet] = []
        gop_start: float | None = None
        for packet in container.demux(stream):
            if packet.size == 0:
                continue
            if packet.is_keyframe:
                if full:
                    yield from self._drain()
                    self._context.skip_frame = "NONKEY"
                    full = False
                gop, gop_start = [packet], _packet_time(packet)
                yield from self._decode(packet)
            elif full:
                yield from self._decode(packet)
            elif gop:
                gop.append(packet)
                time = _packet_time(packet)
                if (
                    time is not None
                    and gop_start is not None
                    and time - gop_start > SPARSE_KEYFRAME_SECONDS
                ):
                    yield from self._drain()
                    self._context.skip_frame = "DEFAULT"
                    full = True
                    for buffered in gop:
                        yield from self._decode(buffered)
                    gop = []
            # A non-key packet before the first keyframe has no reference to
            # decode against, so it is passed over.
        yield from self._drain()

    def _decode(self, packet: Packet) -> list[VideoFrame]:
        try:
            return list(self._context.decode(packet))
        except av.error.InvalidDataError:
            self.damaged_packets += 1
            return []

    def _drain(self) -> Iterator[VideoFrame]:
        """Emit every frame the decoder still holds, then reset it for more input."""
        try:
            yield from self._context.decode(None)
        except av.error.InvalidDataError:
            self.damaged_packets += 1
        self._context.flush_buffers()


def _pixel_aspect(stream: VideoStream) -> float:
    """Width of one stored pixel relative to its height; 1 when unset."""
    aspect = stream.sample_aspect_ratio
    return float(aspect) if aspect and float(aspect) > 0 else 1.0


def _packet_time(packet: Packet) -> float | None:
    stamp = packet.pts if packet.pts is not None else packet.dts
    if stamp is None or packet.time_base is None:
        return None
    return float(stamp * packet.time_base)


@dataclass(frozen=True)
class _Geometry:
    """Tile size and orientation, fixed from the first frame kept."""

    tile_width: int
    tile_height: int
    quarter_turns: int

    @classmethod
    def of(cls, frame: VideoFrame, pixel_aspect: float) -> _Geometry:
        width, height = frame.width * pixel_aspect, float(frame.height)
        # The display matrix rotates counterclockwise; a quarter turn swaps the
        # displayed width and height.
        turns = round((frame.rotation or 0) / 90) % 4
        if turns % 2:
            width, height = height, width
        tile_width, tile_height = tile_size(width, height)
        return cls(tile_width, tile_height, turns)

    def thumbnail(self, frame: VideoFrame) -> Image.Image:
        width, height = self.tile_width, self.tile_height
        if self.quarter_turns % 2:
            width, height = height, width
        image = frame.reformat(
            width=width, height=height, format="rgb24", interpolation="AREA"
        ).to_image()
        transpose = _QUARTER_TURNS.get(self.quarter_turns)
        return image.transpose(transpose) if transpose is not None else image


__all__ = ["StoryboardUnavailable", "generate_storyboard", "min_tile_spacing"]
