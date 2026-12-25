"""The pixels of a project raster overlay: what is accepted, and how it is drawn.

ACCEPTED: one still PNG or WebP image, read from its bytes (the declared
content type is never trusted), at most ``MAX_IMAGE_SIDE`` pixels on a side
and ``MAX_IMAGE_PIXELS`` in all. A map draws an overlay as one GPU texture,
and WebGL guarantees far less than desktop drivers report, so a larger image
is a layer that silently fails to draw on some viewers' machines. The pixel
cap also bounds the RGBA buffer the API decodes, which is what keeps a
public read from pinning a worker's memory.

THE IMAGE IS A NORTH-UP LONGITUDE/LATITUDE GRID (EPSG:4326, what a model on a
lat/lon grid or ``gdalwarp -t_srs EPSG:4326`` writes): its rows are evenly
spaced in latitude. The map is Web Mercator, where they are not, and a map
library stretching an image between four corners spaces rows evenly in
Mercator. Left alone, a county-sized raster would sit tens of metres off
in its middle. ``mercator_rendition`` resamples the rows once so each lands
on its own latitude; nearest-row sampling keeps every colour one the legend
names (blending would invent contour colours that are in no key).
"""

from __future__ import annotations

import io
import threading
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np
from PIL import Image, UnidentifiedImageError

#: Formats a map overlay may be, by the name Pillow reads off the bytes.
OVERLAY_IMAGE_FORMATS: dict[str, str] = {"PNG": "image/png", "WEBP": "image/webp"}
MAX_IMAGE_SIDE = 8192
MAX_IMAGE_PIXELS = 4096 * 4096
#: The latitude Web Mercator stops at.
MERCATOR_MAX_LATITUDE = 85.0511
_RENDITION_CACHE_BYTES = 128 * 1024 * 1024


class RasterOverlayImageError(ValueError):
    """Bytes that cannot be drawn as an overlay, with the reason a person can act on."""


@dataclass(frozen=True)
class OverlayImage:
    content_type: str
    width: int
    height: int


@contextmanager
def _opened(data: bytes) -> Iterator[Image.Image]:
    """The image, with every Pillow failure answered as an unreadable image."""

    try:
        with Image.open(io.BytesIO(data)) as image:
            yield image
    except RasterOverlayImageError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise RasterOverlayImageError("The file is not a readable PNG or WebP image") from exc


def inspect_overlay_image(data: bytes) -> OverlayImage:
    """Read the header and verify the stream; refuse anything not drawable."""

    with _opened(data) as image:
        image_format = image.format or ""
        width, height = image.size
        frames = getattr(image, "n_frames", 1)
        if image_format not in OVERLAY_IMAGE_FORMATS:
            raise RasterOverlayImageError("Map overlays must be PNG or WebP images")
        if frames > 1:
            raise RasterOverlayImageError("Map overlays must be still images, not animations")
        _check_size(width, height)
        image.verify()
    return OverlayImage(
        content_type=OVERLAY_IMAGE_FORMATS[image_format], width=width, height=height
    )


def _check_size(width: int, height: int) -> None:
    if width <= 0 or height <= 0:
        raise RasterOverlayImageError("The image has no pixels")
    if width > MAX_IMAGE_SIDE or height > MAX_IMAGE_SIDE or width * height > MAX_IMAGE_PIXELS:
        raise RasterOverlayImageError(
            f"Map overlays are limited to {MAX_IMAGE_SIDE} pixels on a side and "
            f"{MAX_IMAGE_PIXELS:,} pixels in all; this image is {width} x {height}"
        )


def _mercator_y(latitude: float | np.ndarray) -> float | np.ndarray:
    return np.log(np.tan(np.pi / 4 + np.radians(latitude) / 2))


def mercator_rows(height: int, *, south: float, north: float) -> np.ndarray:
    """For each output row, top first, the source row whose latitude it shows."""

    top, bottom = _mercator_y(north), _mercator_y(south)
    centres = top + (np.arange(height) + 0.5) * (bottom - top) / height
    latitudes = np.degrees(2 * np.arctan(np.exp(centres)) - np.pi / 2)
    rows = np.floor((north - latitudes) / (north - south) * height)
    return np.clip(rows, 0, height - 1).astype(np.intp)


def mercator_rendition(data: bytes, *, south: float, north: float) -> bytes:
    """The overlay as a PNG whose rows are evenly spaced in Web Mercator."""

    with _opened(data) as image:
        _check_size(*image.size)
        pixels = np.asarray(image.convert("RGBA"))
    rows = mercator_rows(pixels.shape[0], south=south, north=north)
    out = io.BytesIO()
    Image.fromarray(pixels[rows], "RGBA").save(out, format="PNG", compress_level=6)
    return out.getvalue()


def rendition_version(file_id: uuid.UUID, south: float, north: float) -> str:
    """Names one rendition: the source file and the latitudes it was warped for.

    Part of the image URL, so a replaced image or moved bounds is a new URL and
    a browser holding the old one can cache it forever.
    """

    return f"{file_id.hex}-{_latitude_token(south)}-{_latitude_token(north)}"


def _latitude_token(latitude: float) -> str:
    # Micro-degrees (~0.1 m) as an integer, so the token is path-safe and two
    # spellings of one float never name two renditions.
    return str(int(round(latitude * 1_000_000)))


class _RenditionCache:
    """Renditions by version, evicted oldest-first past a byte budget.

    A rendition is a pure function of its version, so a hit is always right;
    the cache only spares a worker re-decoding the same image per viewer.
    """

    def __init__(self, budget: int) -> None:
        self._budget = budget
        self._size = 0
        self._entries: OrderedDict[str, bytes] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, version: str) -> bytes | None:
        with self._lock:
            body = self._entries.get(version)
            if body is not None:
                self._entries.move_to_end(version)
            return body

    def put(self, version: str, body: bytes) -> None:
        if len(body) > self._budget:
            return
        with self._lock:
            previous = self._entries.pop(version, None)
            if previous is not None:
                self._size -= len(previous)
            self._entries[version] = body
            self._size += len(body)
            while self._size > self._budget:
                _, evicted = self._entries.popitem(last=False)
                self._size -= len(evicted)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._size = 0


rendition_cache = _RenditionCache(_RENDITION_CACHE_BYTES)

_render_locks: dict[str, threading.Lock] = {}
_render_locks_guard = threading.Lock()


def cached_rendition(version: str, render: Callable[[], bytes]) -> bytes:
    """The rendition for ``version``, rendering it at most once at a time.

    Many viewers opening a newly published overlay together would otherwise
    each decode the full image (up to 64 MB of RGBA apiece); the first
    renders and the rest wait for its result.
    """

    cached = rendition_cache.get(version)
    if cached is not None:
        return cached
    with _render_locks_guard:
        lock = _render_locks.setdefault(version, threading.Lock())
    try:
        with lock:
            cached = rendition_cache.get(version)
            if cached is not None:
                return cached
            body = render()
            rendition_cache.put(version, body)
            return body
    finally:
        with _render_locks_guard:
            if not lock.locked():
                _render_locks.pop(version, None)


__all__ = [
    "MAX_IMAGE_PIXELS",
    "MAX_IMAGE_SIDE",
    "MERCATOR_MAX_LATITUDE",
    "OVERLAY_IMAGE_FORMATS",
    "OverlayImage",
    "RasterOverlayImageError",
    "inspect_overlay_image",
    "mercator_rendition",
    "mercator_rows",
    "rendition_cache",
    "rendition_version",
]
