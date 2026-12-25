"""Import spreadsheet source blobs into persisted Univer workbook state."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.cell.cell import Cell
from openpyxl.styles import Border, Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet

from backend.core.spreadsheets.workbook import (
    DEFAULT_WORKSHEET_COLUMN_COUNT,
    DEFAULT_WORKSHEET_ROW_COUNT,
    normalize_workbook_bounds,
)

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_XLS_MIME = "application/vnd.ms-excel"
_ODS_MIME = "application/vnd.oasis.opendocument.spreadsheet"

_HORIZONTAL_ALIGN = {
    "left": 1,
    "center": 2,
    "right": 3,
    "justify": 4,
    "distributed": 6,
}
_VERTICAL_ALIGN = {
    "top": 1,
    "center": 2,
    "bottom": 3,
}
_BORDER_STYLES = {
    "thin": 1,
    "hair": 2,
    "dotted": 3,
    "dashed": 4,
    "dashDot": 5,
    "dashDotDot": 6,
    "double": 7,
    "medium": 8,
    "mediumDashed": 9,
    "mediumDashDot": 10,
    "mediumDashDotDot": 11,
    "slantDashDot": 12,
    "thick": 13,
}


class SpreadsheetImportError(ValueError):
    """Raised when a source blob cannot be imported as a spreadsheet."""


@dataclass(frozen=True)
class WorkbookImportResult:
    state_json: dict[str, Any]
    normalized_mime_type: str


class _StyleRegistry:
    def __init__(self) -> None:
        self.styles: dict[str, dict[str, Any]] = {}
        self._by_signature: dict[str, str] = {}

    def add(self, style: dict[str, Any]) -> str | None:
        if not style:
            return None
        signature = json.dumps(style, sort_keys=True, separators=(",", ":"))
        existing = self._by_signature.get(signature)
        if existing is not None:
            return existing
        style_id = f"s{len(self.styles) + 1}"
        self.styles[style_id] = style
        self._by_signature[signature] = style_id
        return style_id


def import_source_workbook(
    *,
    data: bytes,
    filename: str,
    mime_type: str,
    workbook_name: str,
) -> WorkbookImportResult:
    """Return a Univer ``IWorkbookData`` snapshot for source workbook bytes."""

    xlsx_data = _ensure_xlsx(data=data, filename=filename, mime_type=mime_type)
    try:
        workbook = load_workbook(io.BytesIO(xlsx_data), data_only=False, rich_text=False)
    except Exception as exc:  # noqa: BLE001
        raise SpreadsheetImportError("source workbook could not be read") from exc

    styles = _StyleRegistry()
    sheet_order: list[str] = []
    sheets: dict[str, dict[str, Any]] = {}

    for index, worksheet in enumerate(workbook.worksheets, start=1):
        sheet_id = f"sheet{index}"
        sheet_order.append(sheet_id)
        sheets[sheet_id] = _worksheet_to_univer(
            worksheet,
            sheet_id=sheet_id,
            styles=styles,
        )

    state = {
        "id": "workbook-1",
        "name": workbook_name,
        "styles": styles.styles,
        "sheetOrder": sheet_order,
        "sheets": sheets,
        "custom": {"lodge": {"source_import": "document_blob"}},
    }
    return WorkbookImportResult(
        state_json=normalize_workbook_bounds(
            state,
            enforce_excel_limits=True,
            workbook_name=workbook_name,
        ),
        normalized_mime_type=_XLSX_MIME,
    )


def _ensure_xlsx(*, data: bytes, filename: str, mime_type: str) -> bytes:
    lower = filename.lower()
    if lower.endswith(".xlsx") or mime_type == _XLSX_MIME:
        return data
    if lower.endswith((".xls", ".ods")) or mime_type in {_XLS_MIME, _ODS_MIME}:
        try:
            import backend.core.wopi.uno_client as uno_client

            return uno_client.convert(data, to_format="xlsx")
        except Exception as exc:  # noqa: BLE001
            raise SpreadsheetImportError("source workbook normalization failed") from exc
    raise SpreadsheetImportError("unsupported spreadsheet source format")


def _worksheet_to_univer(
    worksheet: Worksheet,
    *,
    sheet_id: str,
    styles: _StyleRegistry,
) -> dict[str, Any]:
    max_row = min(max(worksheet.max_row or 1, 1), DEFAULT_WORKSHEET_ROW_COUNT)
    max_column = min(max(worksheet.max_column or 1, 1), DEFAULT_WORKSHEET_COLUMN_COUNT)
    cell_data: dict[str, dict[str, dict[str, Any]]] = {}

    for row in worksheet.iter_rows(max_row=max_row, max_col=max_column):
        for cell in row:
            payload = _cell_to_univer(cell, styles)
            if payload:
                cell_data.setdefault(str(cell.row - 1), {})[str(cell.column - 1)] = payload

    return {
        "id": sheet_id,
        "name": worksheet.title,
        "tabColor": _openpyxl_color(worksheet.sheet_properties.tabColor) or "",
        "hidden": 0 if worksheet.sheet_state == "visible" else 1,
        "freeze": _freeze_to_univer(worksheet),
        "rowCount": DEFAULT_WORKSHEET_ROW_COUNT,
        "columnCount": DEFAULT_WORKSHEET_COLUMN_COUNT,
        "mergeData": _merge_data(worksheet),
        "cellData": cell_data,
        "rowData": _row_data(worksheet),
        "columnData": _column_data(worksheet),
    }


def _cell_to_univer(cell: Cell, styles: _StyleRegistry) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    value = cell.value
    if isinstance(value, str) and value.startswith("="):
        payload["f"] = value
    elif value is not None:
        payload["v"] = _json_cell_value(value)

    style = _style_from_cell(cell)
    style_id = styles.add(style)
    if style_id is not None:
        payload["s"] = style_id
    return payload


def _json_cell_value(value: Any) -> str | int | float | bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float) and not isinstance(value, bool):
        return value
    return str(value)


def _style_from_cell(cell: Cell) -> dict[str, Any]:
    style: dict[str, Any] = {}
    style.update(_font_style(cell.font))
    style.update(_fill_style(cell.fill))
    style.update(_border_style(cell.border))
    if cell.number_format and cell.number_format != "General":
        style["n"] = {"pattern": cell.number_format}
    if cell.alignment:
        horizontal = _HORIZONTAL_ALIGN.get(str(cell.alignment.horizontal or ""))
        vertical = _VERTICAL_ALIGN.get(str(cell.alignment.vertical or ""))
        if horizontal:
            style["ht"] = horizontal
        if vertical:
            style["vt"] = vertical
        if cell.alignment.wrap_text:
            style["tb"] = 3
        if cell.alignment.text_rotation:
            style["tr"] = {"a": int(cell.alignment.text_rotation)}
    return style


def _font_style(font: Font) -> dict[str, Any]:
    style: dict[str, Any] = {}
    if font.name:
        style["ff"] = font.name
    if font.sz:
        style["fs"] = float(font.sz)
    if font.bold:
        style["bl"] = 1
    if font.italic:
        style["it"] = 1
    if font.underline:
        style["ul"] = {"s": 1}
    if font.strike:
        style["st"] = {"s": 1}
    color = _openpyxl_color(font.color)
    if color:
        style["cl"] = {"rgb": color}
    return style


def _fill_style(fill: PatternFill) -> dict[str, Any]:
    if fill.fill_type is None:
        return {}
    color = _openpyxl_color(fill.fgColor)
    return {"bg": {"rgb": color}} if color else {}


def _border_style(border: Border) -> dict[str, Any]:
    sides = {
        "t": border.top,
        "r": border.right,
        "b": border.bottom,
        "l": border.left,
    }
    result: dict[str, Any] = {}
    for key, side in sides.items():
        if side is None or not side.style:
            continue
        style_id = _BORDER_STYLES.get(str(side.style))
        color = _openpyxl_color(side.color)
        if style_id:
            result[key] = {"s": style_id, "cl": {"rgb": color or "#000000"}}
    return {"bd": result} if result else {}


def _openpyxl_color(color: Any) -> str | None:
    if color is None:
        return None
    rgb = getattr(color, "rgb", None)
    if isinstance(rgb, str):
        if len(rgb) == 8:
            rgb = rgb[2:]
        if len(rgb) == 6:
            return f"#{rgb.upper()}"
    return None


def _freeze_to_univer(worksheet: Worksheet) -> dict[str, int]:
    panes = worksheet.freeze_panes
    if panes is None:
        return {"xSplit": 0, "ySplit": 0, "startRow": 0, "startColumn": 0}
    if isinstance(panes, str):
        from openpyxl.utils.cell import coordinate_to_tuple

        row_1, col_1 = coordinate_to_tuple(panes)
        row = row_1 - 1
        col = col_1 - 1
    else:
        row = getattr(panes, "row", 1) - 1
        col = getattr(panes, "column", 1) - 1
    return {
        "xSplit": max(col, 0),
        "ySplit": max(row, 0),
        "startRow": max(row, 0),
        "startColumn": max(col, 0),
    }


def _merge_data(worksheet: Worksheet) -> list[dict[str, int]]:
    ranges: list[dict[str, int]] = []
    for merged in worksheet.merged_cells.ranges:
        ranges.append(
            {
                "startRow": merged.min_row - 1,
                "startColumn": merged.min_col - 1,
                "endRow": merged.max_row - 1,
                "endColumn": merged.max_col - 1,
            }
        )
    return ranges


def _row_data(worksheet: Worksheet) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for index, dimension in worksheet.row_dimensions.items():
        payload: dict[str, Any] = {}
        if dimension.height:
            payload["h"] = float(dimension.height)
        if dimension.hidden:
            payload["hd"] = 1
        if payload:
            rows[str(index - 1)] = payload
    return rows


def _column_data(worksheet: Worksheet) -> dict[str, dict[str, Any]]:
    columns: dict[str, dict[str, Any]] = {}
    for key, dimension in worksheet.column_dimensions.items():
        index = _column_index_zero_based(key)
        if index is None:
            continue
        payload: dict[str, Any] = {}
        if dimension.width:
            payload["w"] = float(dimension.width) * 7
        if dimension.hidden:
            payload["hd"] = 1
        if payload:
            columns[str(index)] = payload
    return columns


def _column_index_zero_based(key: str) -> int | None:
    if not key:
        return None
    try:
        from openpyxl.utils import column_index_from_string

        return column_index_from_string(key) - 1
    except Exception:  # noqa: BLE001
        return None


def is_supported_spreadsheet_source(*, filename: str, mime_type: str) -> bool:
    lower = Path(filename).suffix.lower()
    return lower in {".xlsx", ".xls", ".ods"} or mime_type in {_XLSX_MIME, _XLS_MIME, _ODS_MIME}


__all__ = [
    "SpreadsheetImportError",
    "WorkbookImportResult",
    "import_source_workbook",
    "is_supported_spreadsheet_source",
]
