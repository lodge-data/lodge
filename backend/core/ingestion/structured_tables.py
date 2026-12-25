"""Structured-table parsing and connector grouping helpers."""

from __future__ import annotations

import io
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from backend.core.ingestion.categories import classify
from backend.core.storage.base import FileInfo

MAX_ROWS = 500_000
MAX_COLUMNS = 200
MAX_SOURCE_FILENAME_LENGTH = 512


def _ingest_row_cap() -> int:
    """Row cap applied when parsing an uploaded file into a DataFrame.

    Defaults to ``MAX_ROWS`` (500k) so the native ingest path is unchanged.
    Operators running the Iceberg engine at scale raise ``max_ingest_rows`` so
    a large upload isn't silently truncated at 500k. Read at call time so the
    setting takes effect without re-importing this module."""
    from backend.config import settings

    return settings.max_ingest_rows or MAX_ROWS

_EXCEL_EXTENSIONS = {".xlsx", ".xls", ".ods"}
_CSV_EXTENSIONS = {".csv", ".tsv"}


@dataclass(frozen=True)
class ParsedTable:
    """One DataFrame plus its source-table identity inside a file."""

    dataframe: pd.DataFrame
    display_name: str
    source_filename: str
    source_path_suffix: str | None = None
    sheet_name: str | None = None
    sheet_index: int | None = None
    table_index: int = 0
    table_count: int = 1


def is_excel_file(filename: str) -> bool:
    return Path(filename).suffix.lower() in _EXCEL_EXTENSIONS


def is_csv_file(filename: str) -> bool:
    return Path(filename).suffix.lower() in _CSV_EXTENSIONS


def _sanitize_sheet_label(value: Any) -> str:
    label = str(value).strip()
    return label or "Sheet"


def _bounded_name(value: str, limit: int = 256) -> str:
    stripped = value.strip()
    if len(stripped) <= limit:
        return stripped
    if limit <= 3:
        return stripped[:limit]
    return stripped[: limit - 3].rstrip() + "..."


def _prepare_dataframe(df: pd.DataFrame, *, label: str) -> pd.DataFrame | None:
    from backend.core.tables.ingestion.core import sanitize_and_deduplicate_columns

    if len(df.columns) == 0:
        return None
    if len(df.columns) > MAX_COLUMNS:
        raise ValueError(f"{label}: too many columns ({len(df.columns)}), max is {MAX_COLUMNS}")
    prepared = df.copy()
    prepared.columns = sanitize_and_deduplicate_columns([str(c) for c in prepared.columns])
    return prepared


def parse_file_tables(data: bytes, filename: str) -> list[ParsedTable]:
    """Parse CSV/TSV/Excel bytes into one or more table payloads.

    Excel workbooks materialize one table per non-empty worksheet. CSV and
    TSV files materialize one table. Empty worksheets are ignored; a file
    with no materializable tables is rejected explicitly by the caller.
    """

    from backend.core.security.malware import scan_bytes

    scan_bytes(data)
    lower = filename.lower()
    if lower.endswith((".xlsx", ".xls", ".ods")):
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, nrows=_ingest_row_cap())
        parsed: list[ParsedTable] = []
        non_empty = [
            (sheet_index, _sanitize_sheet_label(sheet_name), df)
            for sheet_index, (sheet_name, df) in enumerate(sheets.items())
            if len(df.columns) > 0
        ]
        total = len(non_empty)
        for index, (sheet_index, sheet_name, df) in enumerate(non_empty):
            prepared = _prepare_dataframe(df, label=sheet_name)
            if prepared is None:
                continue
            display_name = (
                filename if total == 1 else _bounded_name(f"{Path(filename).stem} - {sheet_name}")
            )
            parsed.append(
                ParsedTable(
                    dataframe=prepared,
                    display_name=display_name,
                    source_filename=_bounded_name(
                        f"{filename}#{sheet_name}",
                        MAX_SOURCE_FILENAME_LENGTH,
                    ),
                    source_path_suffix=f"sheet={sheet_name}",
                    sheet_name=sheet_name,
                    sheet_index=sheet_index,
                    table_index=index,
                    table_count=total,
                )
            )
        return parsed

    if lower.endswith(".tsv"):
        df = pd.read_csv(io.BytesIO(data), sep="\t", nrows=_ingest_row_cap())
    else:
        df = pd.read_csv(io.BytesIO(data), nrows=_ingest_row_cap())

    prepared = _prepare_dataframe(df, label=filename)
    return (
        [
            ParsedTable(
                dataframe=prepared,
                display_name=_bounded_name(filename),
                source_filename=_bounded_name(filename, MAX_SOURCE_FILENAME_LENGTH),
            )
        ]
        if prepared is not None
        else []
    )


def _csv_bundle_key(folder_path: str) -> str:
    return f"csv-bundle:{folder_path or '/'}"


def structured_group_summaries(files_list: list[FileInfo]) -> list[dict[str, Any]]:
    """Assign and summarize structured-table groups for connector files."""

    csv_by_folder: dict[str, list[FileInfo]] = defaultdict(list)
    groups: dict[str, dict[str, Any]] = {}

    for file_info in files_list:
        name = file_info.name or file_info.path
        if classify(file_info.mime_type, name) != "spreadsheets":
            continue
        if is_excel_file(name):
            key = f"workbook:{file_info.path}"
            label = name
            file_info.structured_group = {
                "kind": "workbook",
                "key": key,
                "label": label,
                "folder_path": file_info.folder_path or "",
                "file_count": 1,
            }
            groups[key] = {
                "kind": "workbook",
                "key": key,
                "label": label,
                "folder_path": file_info.folder_path or "",
                "file_count": 1,
                "total_bytes": file_info.size,
            }
        elif is_csv_file(name):
            csv_by_folder[file_info.folder_path or ""].append(file_info)

    for folder_path, csv_files in csv_by_folder.items():
        if len(csv_files) < 2:
            continue
        key = _csv_bundle_key(folder_path)
        label = f"{folder_path or 'Selected scope'} CSV bundle"
        sorted_files = sorted(csv_files, key=lambda item: (item.name or item.path, item.path))
        for index, file_info in enumerate(sorted_files):
            file_info.structured_group = {
                "kind": "csv_bundle",
                "key": key,
                "label": label,
                "folder_path": folder_path,
                "file_count": len(sorted_files),
                "file_index": index,
            }
        groups[key] = {
            "kind": "csv_bundle",
            "key": key,
            "label": label,
            "folder_path": folder_path,
            "file_count": len(sorted_files),
            "total_bytes": sum(item.size for item in sorted_files),
        }

    return sorted(groups.values(), key=lambda group: (group["kind"], group["label"]))
