"""Importable pptx helpers, staged into the run_python sandbox as
``lodge_skills.pptx`` when the pptx skill is loaded.

Standalone by design: stdlib + python-pptx (+ Pillow for image sizing) only —
the roots the sandbox allows. No backend imports; this runs inside the jail.
Third-party imports are lazy (inside functions), mirroring ``lodge_skills.docx``.

A deck is built slide by slide on top of python-pptx's default template, with a
consistent professional theme applied as each slide is added:

- structure: new_presentation, add_title_slide, add_section_slide,
             add_closing_slide
- content:   add_bullets_slide, add_two_content_slide, add_table_slide,
             add_image_slide, add_chart_slide
- polish:    add_speaker_notes, set_footer, normalize_fonts
- read:      audit_deck

Rendering/visual verification is a run_python action (verify_document), not a
library call, because it needs the LibreOffice sidecar the sandbox cannot reach.
"""

from __future__ import annotations

from typing import Any

# House theme — deep navy primary with a blue accent, neutral text. Override
# per call where a brief calls for it, or recolor at the end with normalize_*.
PRIMARY = "1F3864"
ACCENT = "2E74B5"
TEXT = "262626"
MUTED = "595959"
LIGHT = "EEF2F8"  # alternating table-row fill
WHITE = "FFFFFF"
TITLE_FONT = "Calibri"
BODY_FONT = "Calibri"

# Default widescreen slide size (EMU via Inches at call time).
_WIDE_IN = (13.333, 7.5)


# ----------------------------------------------------------------- internal

def _rgb(value: str):
    from pptx.dml.color import RGBColor

    return RGBColor.from_string(str(value).lstrip("#"))


def _apply_run(
    run,
    *,
    size: float | None = None,
    bold: bool | None = None,
    italic: bool | None = None,
    color: str | None = None,
    font: str | None = None,
) -> None:
    from pptx.util import Pt

    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if italic is not None:
        run.font.italic = italic
    if color:
        run.font.color.rgb = _rgb(color)
    if font:
        run.font.name = font


def _slide(prs, layout_idx: int):
    layouts = prs.slide_layouts
    idx = layout_idx if 0 <= layout_idx < len(layouts) else len(layouts) - 1
    return prs.slides.add_slide(layouts[idx])


def _style_title(slide, *, size: float = 30, color: str = PRIMARY, font: str = TITLE_FONT):
    title = slide.shapes.title
    if title is None:
        return None
    for paragraph in title.text_frame.paragraphs:
        for run in paragraph.runs:
            _apply_run(run, size=size, bold=True, color=color, font=font)
    return title


def _body_placeholder(slide):
    """The first non-title placeholder (the content area)."""
    for placeholder in slide.placeholders:
        if placeholder.placeholder_format.idx != 0:
            return placeholder
    return None


def _bullet_parts(item: Any) -> tuple[str, int, bool]:
    """Normalize a bullet to (text, level, bold). Accepts a str, a
    ``(text, level)`` pair, or a dict with text/level/bold keys."""
    if isinstance(item, dict):
        return str(item.get("text", "")), int(item.get("level", 0)), bool(item.get("bold", False))
    if isinstance(item, (list, tuple)):
        text = str(item[0]) if item else ""
        level = int(item[1]) if len(item) > 1 else 0
        return text, level, False
    return str(item), 0, False


def _fill_bullets(
    text_frame, bullets, *, base_size: float = 18, heading: str | None = None
) -> None:
    text_frame.word_wrap = True
    text_frame.clear()
    first = True
    if heading:
        paragraph = text_frame.paragraphs[0]
        first = False
        run = paragraph.add_run()
        run.text = heading
        _apply_run(run, size=base_size, bold=True, color=ACCENT, font=BODY_FONT)
    for item in bullets or []:
        text, level, bold = _bullet_parts(item)
        level = max(0, min(level, 4))
        paragraph = text_frame.paragraphs[0] if first else text_frame.add_paragraph()
        first = False
        paragraph.level = level
        run = paragraph.add_run()
        run.text = text
        _apply_run(
            run,
            size=max(base_size - 2 * level, 12),
            bold=bold,
            color=TEXT,
            font=BODY_FONT,
        )


def _set_textbox(text_frame, text, *, size, color=TEXT, font=BODY_FONT, align=None, bold=False):
    from pptx.enum.text import PP_ALIGN

    text_frame.word_wrap = True
    paragraph = text_frame.paragraphs[0]
    if align == "center":
        paragraph.alignment = PP_ALIGN.CENTER
    elif align == "right":
        paragraph.alignment = PP_ALIGN.RIGHT
    run = paragraph.add_run()
    run.text = text
    _apply_run(run, size=size, bold=bold, color=color, font=font)


def _accent_bar(slide, prs, *, color: str = ACCENT):
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches

    bar = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        0,
        prs.slide_height - Inches(0.22),
        prs.slide_width,
        Inches(0.22),
    )
    bar.fill.solid()
    bar.fill.fore_color.rgb = _rgb(color)
    bar.line.fill.background()
    bar.shadow.inherit = False
    return bar


def _divider_slide(prs, title, subtitle, *, align: str):
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches

    slide = _slide(prs, 6)  # Blank
    background = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, prs.slide_height
    )
    background.fill.solid()
    background.fill.fore_color.rgb = _rgb(PRIMARY)
    background.line.fill.background()
    background.shadow.inherit = False

    box = slide.shapes.add_textbox(
        Inches(1), prs.slide_height / 2 - Inches(1), prs.slide_width - Inches(2), Inches(2)
    )
    frame = box.text_frame
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    alignment = PP_ALIGN.CENTER if align == "center" else PP_ALIGN.LEFT
    title_paragraph = frame.paragraphs[0]
    title_paragraph.alignment = alignment
    title_run = title_paragraph.add_run()
    title_run.text = title
    _apply_run(title_run, size=36, bold=True, color=WHITE, font=TITLE_FONT)
    if subtitle:
        sub_paragraph = frame.add_paragraph()
        sub_paragraph.alignment = alignment
        sub_run = sub_paragraph.add_run()
        sub_run.text = subtitle
        _apply_run(sub_run, size=18, color="C7D3E8", font=BODY_FONT)
    return slide


def _content_box(prs, *, reserve_bottom_in: float = 0.0):
    """Left/top/width/height (EMU) of the area below the title bar."""
    from pptx.util import Inches

    left = Inches(0.6)
    top = Inches(1.6)
    width = prs.slide_width - Inches(1.2)
    height = prs.slide_height - Inches(2.2) - Inches(reserve_bottom_in)
    return left, top, width, height


def _open(source: Any):
    from pptx import Presentation

    return Presentation(source) if isinstance(source, str) else source


# ------------------------------------------------------------- structure

def new_presentation(
    title: str | None = None, subtitle: str | None = None, *, widescreen: bool = True
):
    """Fresh deck (16:9 by default). With ``title`` adds a title slide first."""
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    if widescreen:
        prs.slide_width = Inches(_WIDE_IN[0])
        prs.slide_height = Inches(_WIDE_IN[1])
    if title:
        add_title_slide(prs, title, subtitle)
    return prs


def add_title_slide(prs, title: str, subtitle: str | None = None):
    """Opening slide: large title, optional subtitle, accent bar."""
    slide = _slide(prs, 0)  # Title Slide
    slide.shapes.title.text = title
    _style_title(slide, size=44, color=PRIMARY)
    if subtitle is not None:
        placeholder = _body_placeholder(slide)
        if placeholder is not None:
            placeholder.text = subtitle
            for paragraph in placeholder.text_frame.paragraphs:
                for run in paragraph.runs:
                    _apply_run(run, size=20, color=MUTED, font=BODY_FONT)
    _accent_bar(slide, prs)
    return slide


def add_section_slide(prs, title: str, subtitle: str | None = None):
    """Full-bleed divider slide (primary background, white title)."""
    return _divider_slide(prs, title, subtitle, align="left")


def add_closing_slide(prs, title: str = "Thank you", subtitle: str | None = None):
    """Closing divider slide (centered) — e.g. summary or contact."""
    return _divider_slide(prs, title, subtitle, align="center")


# --------------------------------------------------------------- content

def add_bullets_slide(prs, title: str, bullets, *, base_size: float = 18):
    """Title + a bulleted body. ``bullets`` items may be str, (text, level),
    or {"text","level","bold"}."""
    slide = _slide(prs, 1)  # Title and Content
    slide.shapes.title.text = title
    _style_title(slide, size=30)
    body = _body_placeholder(slide)
    if body is not None:
        _fill_bullets(body.text_frame, bullets, base_size=base_size)
    return slide


def add_two_content_slide(
    prs,
    title: str,
    left,
    right,
    *,
    left_heading: str | None = None,
    right_heading: str | None = None,
):
    """Title + two bulleted columns, each with an optional accent heading."""
    slide = _slide(prs, 3)  # Two Content
    slide.shapes.title.text = title
    _style_title(slide, size=30)
    bodies = [ph for ph in slide.placeholders if ph.placeholder_format.idx != 0]
    columns = ((left, left_heading), (right, right_heading))
    for placeholder, (bullets, heading) in zip(bodies[:2], columns):
        _fill_bullets(placeholder.text_frame, bullets, base_size=16, heading=heading)
    return slide


def add_table_slide(prs, title: str, headers, rows):
    """Title + a styled table (shaded header, alternating rows)."""
    slide = _slide(prs, 5)  # Title Only
    slide.shapes.title.text = title
    _style_title(slide, size=30)
    left, top, width, height = _content_box(prs)
    n_cols = len(headers)
    n_rows = len(rows) + 1
    table = slide.shapes.add_table(n_rows, n_cols, left, top, width, height).table
    for col, label in enumerate(headers):
        _set_cell(table.cell(0, col), str(label), bold=True, color=WHITE, fill=PRIMARY, size=14)
    for row_index, row in enumerate(rows, start=1):
        fill = LIGHT if row_index % 2 == 0 else WHITE
        for col in range(n_cols):
            value = "" if col >= len(row) or row[col] is None else str(row[col])
            _set_cell(table.cell(row_index, col), value, color=TEXT, fill=fill, size=12)
    return slide


def _set_cell(cell, text, *, bold=False, color=TEXT, fill=WHITE, size=12):
    cell.fill.solid()
    cell.fill.fore_color.rgb = _rgb(fill)
    cell.text = text
    for paragraph in cell.text_frame.paragraphs:
        for run in paragraph.runs:
            _apply_run(run, size=size, bold=bold, color=color, font=BODY_FONT)


def add_image_slide(prs, title: str, image_path: str, caption: str | None = None):
    """Title + an image fit (aspect-preserving) into the content area."""
    from pptx.util import Inches

    slide = _slide(prs, 5)  # Title Only
    slide.shapes.title.text = title
    _style_title(slide, size=30)
    left, top, width, height = _content_box(prs, reserve_bottom_in=0.5 if caption else 0.0)
    draw_w, draw_h = _fit(image_path, int(width), int(height))
    picture_left = left + (int(width) - draw_w) // 2
    slide.shapes.add_picture(image_path, picture_left, top, width=draw_w, height=draw_h)
    if caption:
        box = slide.shapes.add_textbox(left, top + draw_h + Inches(0.1), width, Inches(0.4))
        _set_textbox(box.text_frame, caption, size=12, color=MUTED, align="center")
    return slide


def _fit(image_path: str, max_w: int, max_h: int) -> tuple[int, int]:
    from PIL import Image

    with Image.open(image_path) as image:
        iw, ih = image.size
    if iw <= 0 or ih <= 0:
        return max_w, max_h
    if iw * max_h > ih * max_w:  # image is wider than the box: width-bound
        return max_w, int(max_w * ih / iw)
    return int(max_h * iw / ih), max_h


def add_chart_slide(
    prs,
    title: str,
    categories,
    series,
    *,
    chart_type: str = "column",
    legend: bool = True,
    data_labels: bool = False,
):
    """Title + a native chart. ``series`` is {name: values} or a list of
    (name, values). ``chart_type``: column | bar | line | pie."""
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION

    slide = _slide(prs, 5)  # Title Only
    slide.shapes.title.text = title
    _style_title(slide, size=30)

    chart_data = CategoryChartData()
    chart_data.categories = list(categories)
    pairs = series.items() if isinstance(series, dict) else series
    for name, values in pairs:
        chart_data.add_series(str(name), tuple(values))

    chart_kind = {
        "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "bar": XL_CHART_TYPE.BAR_CLUSTERED,
        "line": XL_CHART_TYPE.LINE_MARKERS,
        "pie": XL_CHART_TYPE.PIE,
    }.get(chart_type, XL_CHART_TYPE.COLUMN_CLUSTERED)

    left, top, width, height = _content_box(prs)
    chart = slide.shapes.add_chart(chart_kind, left, top, width, height, chart_data).chart
    chart.has_legend = bool(legend)
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
        chart.legend.include_in_layout = False
    if data_labels and chart.plots:
        chart.plots[0].has_data_labels = True
    return slide


# ----------------------------------------------------------------- polish

def add_speaker_notes(slide, notes: str):
    """Attach presenter notes to a slide (created on demand)."""
    slide.notes_slide.notes_text_frame.text = str(notes)
    return slide


def set_footer(
    prs, text: str | None = None, *, slide_numbers: bool = True, skip_first: bool = True
):
    """Add a footer line and/or slide numbers to each slide."""
    from pptx.util import Inches

    for index, slide in enumerate(prs.slides):
        if skip_first and index == 0:
            continue
        bottom = prs.slide_height - Inches(0.4)
        if text:
            box = slide.shapes.add_textbox(
                Inches(0.4), bottom, prs.slide_width - Inches(1.6), Inches(0.3)
            )
            _set_textbox(box.text_frame, text, size=9, color=MUTED)
        if slide_numbers:
            number = slide.shapes.add_textbox(
                prs.slide_width - Inches(1.1), bottom, Inches(0.7), Inches(0.3)
            )
            _set_textbox(number.text_frame, str(index + 1), size=9, color=MUTED, align="right")
    return prs


def normalize_fonts(prs, name: str | None = None):
    """Force one consistent font across every run in the deck."""
    font = name or BODY_FONT
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    for run in paragraph.runs:
                        run.font.name = font
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        for paragraph in cell.text_frame.paragraphs:
                            for run in paragraph.runs:
                                run.font.name = font
    return prs


# --------------------------------------------------------------- read

def audit_deck(source: Any) -> dict[str, Any]:
    """An objective structural read of a deck (advisory, not a gate)."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    prs = _open(source)
    slides = list(prs.slides)
    empty_slides = slides_without_title = total_words = 0
    overlong_bullets = images = tables = charts = 0
    bullet_counts: list[int] = []
    for slide in slides:
        title = slide.shapes.title
        has_title = bool(
            title is not None and title.has_text_frame and title.text_frame.text.strip()
        )
        if not has_title:
            slides_without_title += 1
        words = bullets = 0
        for shape in slide.shapes:
            if shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    line = paragraph.text.strip()
                    if line:
                        words += len(line.split())
                        bullets += 1
                        if len(line) > 160:
                            overlong_bullets += 1
            if shape.has_table:
                tables += 1
            if shape.has_chart:
                charts += 1
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                images += 1
        total_words += words
        bullet_counts.append(bullets)
        if words == 0:
            empty_slides += 1
    slide_count = len(slides)
    return {
        "slide_count": slide_count,
        "empty_slides": empty_slides,
        "slides_without_title": slides_without_title,
        "total_words": total_words,
        "words_per_slide": round(total_words / slide_count, 1) if slide_count else 0,
        "max_bullets_on_a_slide": max(bullet_counts) if bullet_counts else 0,
        "overlong_bullets": overlong_bullets,
        "images": images,
        "tables": tables,
        "charts": charts,
        "looks_unfilled": empty_slides > 0,
    }


__all__ = [
    "new_presentation",
    "add_title_slide",
    "add_section_slide",
    "add_closing_slide",
    "add_bullets_slide",
    "add_two_content_slide",
    "add_table_slide",
    "add_image_slide",
    "add_chart_slide",
    "add_speaker_notes",
    "set_footer",
    "normalize_fonts",
    "audit_deck",
]
