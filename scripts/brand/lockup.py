"""Lodge lockup geometry: the mark plus the word "Lodge" as outlined paths.

The word is shaped with HarfBuzz (so kerning matches the font) and converted
to SVG path data, so every lockup renders identically whether or not the
viewer has the typeface installed. An SVG loaded through <img> cannot use the
page's web fonts, which is why a <text> element is not good enough here.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import uharfbuzz as hb
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

WORD = "Lodge"
FONT_FILE = Path(__file__).with_name("fonts") / "archivo-latin-wght-normal.woff2"
FONT_WEIGHT = 700

# The mark, in its 512 x 512 design box, drawn as four round-capped strokes.
MARK_STROKES = (
    "M150 276 L150 416 L362 416 L362 276",
    "M104 314 L256 188 L408 314",
    "M166 210 L256 136 L346 210",
    "M204 128 L256 86 L308 128",
)
MARK_STROKE_WIDTH = 24
# Visible extent of the mark including the round caps (stroke_width / 2).
MARK_BOX = (92.0, 74.0, 420.0, 428.0)


@dataclass(frozen=True)
class Word:
    """Outlined word in font units, y pointing down, baseline at y = 0."""

    path: str
    x_min: float
    y_min: float
    x_max: float
    y_max: float
    cap_height: float

    @property
    def width(self) -> float:
        return self.x_max - self.x_min


def outline_word(
    font_file: Path = FONT_FILE, weight: float = FONT_WEIGHT, text: str = WORD
) -> Word:
    """Shape `text` at the given weight and return its outline."""
    font = TTFont(font_file)
    if "fvar" in font:
        font = instancer.instantiateVariableFont(font, {"wght": weight}, inplace=False)
    font.flavor = None
    buffer = io.BytesIO()
    font.save(buffer)
    hb_font = hb.Font(hb.Face(hb.Blob(buffer.getvalue())))
    hb_buffer = hb.Buffer()
    hb_buffer.add_str(text)
    hb_buffer.guess_segment_properties()
    hb.shape(hb_font, hb_buffer, {"kern": True, "liga": False})

    glyph_set = font.getGlyphSet()
    glyph_order = font.getGlyphOrder()
    path_pen = SVGPathPen(glyph_set)
    bounds_pen = BoundsPen(glyph_set)
    cursor = 0.0
    for info, pos in zip(hb_buffer.glyph_infos, hb_buffer.glyph_positions, strict=True):
        name = glyph_order[info.codepoint]
        # Font space is y-up. Flip to SVG's y-down while placing the glyph.
        transform = (1, 0, 0, -1, cursor + pos.x_offset, -pos.y_offset)
        glyph_set[name].draw(TransformPen(path_pen, transform))
        glyph_set[name].draw(TransformPen(bounds_pen, transform))
        cursor += pos.x_advance
    if bounds_pen.bounds is None:
        raise ValueError(f"{font_file} produced no outline for {text!r}")
    cap_height = float(font["OS/2"].sCapHeight)
    if cap_height <= 0:
        raise ValueError(f"{font_file} has no cap height in its OS/2 table")
    x_min, y_min, x_max, y_max = bounds_pen.bounds
    return Word(path_pen.getCommands(), x_min, y_min, x_max, y_max, cap_height)


def mark_width_for_height(height: float) -> float:
    box_x0, box_y0, box_x1, box_y1 = MARK_BOX
    return height * (box_x1 - box_x0) / (box_y1 - box_y0)


def mark_group(color: str, x: float, y: float, height: float) -> str:
    """The mark scaled so its visible height is `height`, top-left of its ink at (x, y)."""
    box_x0, box_y0, _, box_y1 = MARK_BOX
    scale = height / (box_y1 - box_y0)
    strokes = "".join(
        f'<path d="{d}" stroke="{color}" stroke-width="{MARK_STROKE_WIDTH}" '
        'stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
        for d in MARK_STROKES
    )
    return (
        f'<g transform="translate({x - box_x0 * scale:.3f} {y - box_y0 * scale:.3f}) '
        f'scale({scale:.6f})">{strokes}</g>'
    )


@dataclass(frozen=True)
class PlacedWord:
    """The word at a given cap height, measured in output pixels."""

    word: Word
    cap_px: float

    @property
    def scale(self) -> float:
        return self.cap_px / self.word.cap_height

    @property
    def width(self) -> float:
        return self.word.width * self.scale

    @property
    def descent(self) -> float:
        """How far the ink drops below the baseline (the tail of the g)."""
        return max(self.word.y_max, 0.0) * self.scale

    @property
    def ascent(self) -> float:
        """How far the ink rises above the baseline (the ascender of the d)."""
        return max(-self.word.y_min, 0.0) * self.scale

    def group(self, color: str, ink_left: float, baseline: float) -> str:
        """SVG group with the left edge of the ink at `ink_left` and the baseline at `baseline`."""
        return (
            f'<g transform="translate({ink_left - self.word.x_min * self.scale:.3f} '
            f'{baseline:.3f}) scale({self.scale:.6f})">'
            f'<path d="{self.word.path}" fill="{color}"/></g>'
        )


# Stacked proportions, relative to the mark's visible height: the larger house
# mark, in Archivo.
STACKED_CAP = 0.26
STACKED_GAP = 0.12
STACKED_MARK_SHARE = 250 / 512


def stacked_body(word: Word, color: str, size: float) -> str:
    """Mark above word, centered as one block inside a `size` square."""
    mark_h = size * STACKED_MARK_SHARE
    placed = PlacedWord(word, mark_h * STACKED_CAP)
    gap = mark_h * STACKED_GAP
    block = mark_h + gap + placed.ascent + placed.descent
    top = (size - block) / 2
    baseline = top + mark_h + gap + placed.ascent
    mark_x = (size - mark_width_for_height(mark_h)) / 2
    word_x = (size - placed.width) / 2
    return mark_group(color, mark_x, top, mark_h) + placed.group(color, word_x, baseline)


def svg_document(width: float, height: float, body: str, view_box: str | None = None) -> str:
    view_box = view_box or f"0 0 {width:g} {height:g}"
    return (
        f'<svg width="{width:g}" height="{height:g}" viewBox="{view_box}" fill="none" '
        'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Lodge">'
        f"{body}</svg>\n"
    )
