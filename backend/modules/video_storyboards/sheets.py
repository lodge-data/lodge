"""Pack storyboard tiles into JPEG sprite sheets written back to back.

Only one fine sheet is held in memory at a time; each is encoded and written
to ``out`` as soon as it fills. The overview sheet is assembled at the end by
cropping its tiles back out of the fine sheets already written, so it needs no
second decode of the video and no tile kept in memory for the whole run.
"""

from __future__ import annotations

import io
from itertools import groupby
from typing import IO, Any

from PIL import Image

from backend.modules.video_storyboards.layout import (
    COLUMNS,
    JPEG_QUALITY,
    ROWS,
    TILES_PER_SHEET,
    build_manifest,
    overview_indices,
    sheet_rows,
    tile_cell,
)


class SheetWriter:
    def __init__(self, out: IO[bytes], tile_width: int, tile_height: int) -> None:
        self._out = out
        self.tile_width = tile_width
        self.tile_height = tile_height
        self.times: list[float] = []
        self._sheets: list[tuple[int, int]] = []
        self._canvas: Image.Image | None = None

    @property
    def count(self) -> int:
        return len(self.times)

    def add(self, time: float, tile: Image.Image) -> None:
        """Append the tile shown at ``time`` (seconds, ascending)."""
        if tile.size != (self.tile_width, self.tile_height):
            raise ValueError(f"tile is {tile.size}, expected {self.tile_width}x{self.tile_height}")
        if self.times and time <= self.times[-1]:
            raise ValueError("tile times must be strictly ascending")
        if self._canvas is None:
            self._canvas = self._blank(ROWS)
        _, column, row = tile_cell(len(self.times))
        self._canvas.paste(tile, (column * self.tile_width, row * self.tile_height))
        self.times.append(time)
        if len(self.times) % TILES_PER_SHEET == 0:
            self._flush()

    def finish(self) -> dict[str, Any]:
        """Write the last fine sheet and the overview sheet; return the manifest."""
        if not self.times:
            raise ValueError("a storyboard needs at least one tile")
        self._flush()
        overview = overview_indices(len(self.times))
        self._sheets.append(self._write_jpeg(self._overview_sheet(overview)))
        return build_manifest(
            tile_width=self.tile_width,
            tile_height=self.tile_height,
            times=self.times,
            sheets=self._sheets,
            overview=overview,
        )

    def _flush(self) -> None:
        if self._canvas is None:
            return
        in_sheet = len(self.times) - len(self._sheets) * TILES_PER_SHEET
        rows = sheet_rows(in_sheet)
        sheet = self._canvas.crop((0, 0, COLUMNS * self.tile_width, rows * self.tile_height))
        self._sheets.append(self._write_jpeg(sheet))
        self._canvas = None

    def _overview_sheet(self, indices: list[int]) -> Image.Image:
        canvas = self._blank(sheet_rows(len(indices)))
        placed = list(enumerate(indices))
        for sheet, members in groupby(placed, key=lambda item: tile_cell(item[1])[0]):
            offset, length = self._sheets[sheet]
            self._out.seek(offset)
            with Image.open(io.BytesIO(self._out.read(length))) as source:
                source.load()
                for position, index in members:
                    _, column, row = tile_cell(index)
                    left, top = column * self.tile_width, row * self.tile_height
                    tile = source.crop((left, top, left + self.tile_width, top + self.tile_height))
                    _, to_column, to_row = tile_cell(position)
                    canvas.paste(tile, (to_column * self.tile_width, to_row * self.tile_height))
        self._out.seek(0, io.SEEK_END)
        return canvas

    def _blank(self, rows: int) -> Image.Image:
        return Image.new("RGB", (COLUMNS * self.tile_width, rows * self.tile_height))

    def _write_jpeg(self, image: Image.Image) -> tuple[int, int]:
        encoded = io.BytesIO()
        image.save(encoded, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=False)
        payload = encoded.getvalue()
        offset = self._out.tell()
        self._out.write(payload)
        return offset, len(payload)


__all__ = ["SheetWriter"]
