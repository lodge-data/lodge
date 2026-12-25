"""Storyboard geometry and manifest shape, shared by the generator and the API.

Fine tile ``i`` lives in sheet ``i // 100`` at column ``(i % 100) % 10`` and row
``(i % 100) // 10``. Sheets are ``COLUMNS * tile_width`` wide; the last fine
sheet is only as tall as the rows it uses. One extra overview sheet, at index
``sheet_count``, holds up to ``OVERVIEW_TILES`` fine tiles chosen evenly across
the whole video so a slow link gets coarse coverage of the timeline first.
"""

from __future__ import annotations

import math
from typing import Any

MANIFEST_VERSION = 1
TILE_WIDTH = 240
#: Tile height as a fraction of its width, bounded for any declared picture size.
MIN_TILE_ASPECT = 0.25
MAX_TILE_ASPECT = 4.0
COLUMNS = 10
ROWS = 10
TILES_PER_SHEET = COLUMNS * ROWS
OVERVIEW_TILES = TILES_PER_SHEET
JPEG_QUALITY = 60

#: Upper bound on fine tiles: 20,000 tiles is one per 2 s across 11 hours. A
#: longer or denser video is sampled evenly in time down to this bound (see
#: ``generate.min_tile_spacing``); every tile kept carries its exact time.
MAX_TILES = 20_000
#: Keyframes further apart than this are too sparse to scrub by, so the GOP is
#: decoded in full and filled at ``FILL_INTERVAL_SECONDS``.
SPARSE_KEYFRAME_SECONDS = 4.0
FILL_INTERVAL_SECONDS = 2.0


def even_round(value: float) -> int:
    """``value`` rounded half-up to the nearest even integer, at least 2."""
    return max(2, math.floor(value / 2 + 0.5) * 2)


def tile_size(display_width: float, display_height: float) -> tuple[int, int]:
    """Tile width and height for a picture displayed at the given size."""
    if display_width <= 0 or display_height <= 0:
        raise ValueError("video has no picture size")
    # The picture size comes from an uploaded file. Clamping the aspect keeps a
    # crafted 2x65000 frame from asking for a multi-gigabyte sheet; real video
    # (ultrawide through portrait) sits well inside 1:4..4:1.
    ratio = min(max(display_height / display_width, MIN_TILE_ASPECT), MAX_TILE_ASPECT)
    return TILE_WIDTH, even_round(TILE_WIDTH * ratio)


def tile_cell(index: int) -> tuple[int, int, int]:
    """``(sheet, column, row)`` of fine tile ``index``."""
    within = index % TILES_PER_SHEET
    return index // TILES_PER_SHEET, within % COLUMNS, within // COLUMNS


def sheet_rows(tiles_in_sheet: int) -> int:
    return math.ceil(tiles_in_sheet / COLUMNS)


def overview_indices(total: int) -> list[int]:
    """Fine tile indices spread evenly from the first tile to the last, ascending."""
    if total <= OVERVIEW_TILES:
        return list(range(total))
    step = (total - 1) / (OVERVIEW_TILES - 1)
    # step > 1 here, so rounding keeps the indices distinct and ascending.
    return [math.floor(k * step + 0.5) for k in range(OVERVIEW_TILES)]


def build_manifest(
    *,
    tile_width: int,
    tile_height: int,
    times: list[float],
    sheets: list[tuple[int, int]],
    overview: list[int],
) -> dict[str, Any]:
    """The stored manifest: ``sheets`` holds the fine sheets then the overview sheet."""
    sheet_count = math.ceil(len(times) / TILES_PER_SHEET)
    if len(sheets) != sheet_count + 1:
        raise ValueError("every fine sheet and the overview sheet must be packed")
    return {
        "version": MANIFEST_VERSION,
        "tile_width": tile_width,
        "tile_height": tile_height,
        "columns": COLUMNS,
        "rows": ROWS,
        "times": times,
        "sheet_count": sheet_count,
        "overview": overview,
        "sheets": [[offset, length] for offset, length in sheets],
    }


def public_payload(manifest: dict[str, Any]) -> dict[str, Any]:
    """The ready response: the manifest without the internal byte offsets."""
    return {"status": "ready", **{k: v for k, v in manifest.items() if k != "sheets"}}


def sheet_range(manifest: dict[str, Any], sheet: int) -> tuple[int, int] | None:
    """``(offset, length)`` of sheet ``sheet`` (``sheet_count`` is the overview)."""
    sheets = manifest["sheets"]
    if not 0 <= sheet < len(sheets):
        return None
    offset, length = sheets[sheet]
    return int(offset), int(length)


__all__ = [
    "COLUMNS",
    "FILL_INTERVAL_SECONDS",
    "JPEG_QUALITY",
    "MANIFEST_VERSION",
    "MAX_TILES",
    "OVERVIEW_TILES",
    "ROWS",
    "SPARSE_KEYFRAME_SECONDS",
    "TILES_PER_SHEET",
    "TILE_WIDTH",
    "build_manifest",
    "even_round",
    "overview_indices",
    "public_payload",
    "sheet_range",
    "sheet_rows",
    "tile_cell",
    "tile_size",
]
