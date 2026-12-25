"""Lossless record parsing for HTTP dataset snapshots."""

from __future__ import annotations

import csv
import gzip
import io
import json
import re
import zipfile
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, TextIO

from backend.core.tables.ingestion.column_schema import INTERNAL_SHEET_POSITION_COLUMN

if TYPE_CHECKING:
    from backend.core.connectors.sources.http_dataset.row_filter import RowFilter

ROW_ORIENTATION = "rows"
COLUMN_ORIENTATION = "columns"
RECORD_ORIENTATIONS = (ROW_ORIENTATION, COLUMN_ORIENTATION)

# A records_path segment addresses an array position rather than an object key.
_ARRAY_INDEX_RE = re.compile(r"-?\d+")

# How many object keys an error message names before it summarises the rest.
_KEY_PREVIEW_LIMIT = 20

# Separator between a flattened column and the nested key it came from.
FLATTEN_SEPARATOR = "_"

# Lodge's column naming the spreadsheet row each CSV record sits on.
SHEET_POSITION_COLUMN = INTERNAL_SHEET_POSITION_COLUMN


def csv_sheet_position(*, record_number: int, header_row: int, file_name: str | None) -> str:
    """Where CSV record ``record_number`` (1-based) sits when the file is opened
    as a spreadsheet: the header is on row ``header_row + 1`` and each record
    takes one row after it, even when a quoted cell spans several lines.
    """
    position: dict[str, Any] = {"row": header_row + 1 + record_number, "col": 1}
    if file_name:
        position["file"] = file_name
    return json.dumps(position, separators=(",", ":"))


class HttpDatasetDataError(ValueError):
    """The downloaded dataset does not match its configured contract."""


def parse_records(
    data: bytes,
    *,
    data_format: str,
    records_path: str | None,
    archive_member: str | None,
    required_columns: list[str],
    primary_key: list[str],
    source_row_number_column: str | None = None,
    html_table_index: int = 0,
    max_uncompressed_bytes: int | None = None,
    text_encoding: str = "utf-8",
    record_orientation: str = ROW_ORIENTATION,
    flatten_columns: list[str] | None = None,
    csv_header_row: int = 0,
    row_filter: RowFilter | None = None,
) -> list[dict[str, Any]]:
    return list(
        iter_records(
            data,
            data_format=data_format,
            records_path=records_path,
            archive_member=archive_member,
            required_columns=required_columns,
            primary_key=primary_key,
            source_row_number_column=source_row_number_column,
            html_table_index=html_table_index,
            max_uncompressed_bytes=max_uncompressed_bytes,
            text_encoding=text_encoding,
            record_orientation=record_orientation,
            flatten_columns=flatten_columns,
            csv_header_row=csv_header_row,
            row_filter=row_filter,
        )
    )


def iter_records(
    data: bytes,
    *,
    data_format: str,
    records_path: str | None,
    archive_member: str | None,
    required_columns: list[str],
    primary_key: list[str],
    source_row_number_column: str | None = None,
    html_table_index: int = 0,
    max_uncompressed_bytes: int | None = None,
    text_encoding: str = "utf-8",
    record_orientation: str = ROW_ORIENTATION,
    flatten_columns: list[str] | None = None,
    csv_header_row: int = 0,
    row_filter: RowFilter | None = None,
    labels: dict[str, Any] | None = None,
    file_name: str | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield validated records without expanding a large CSV into memory.

    Every CSV record carries its spreadsheet row in Lodge's sheet position
    column, numbered before ``row_filter`` drops anything, so a synced row can
    name the exact line of the file it came from. The file named is the ZIP
    member for an archive, else ``file_name`` (the downloaded file).

    ``labels`` (the request's sweep values and window date) are stamped onto
    every row before validation, so they can be part of the primary key; they
    never overwrite a column the payload already carries.
    ``row_filter`` drops rows after source row numbers are assigned (so the
    ordinal still identifies the row's position in the file) and before
    primary-key validation (so a discarded row cannot fail the sync).
    Required columns are checked against every source row, kept or not.
    """

    with ExitStack() as stack:
        stream, inner_format = _text_stream(
            stack,
            data=data,
            data_format=data_format,
            archive_member=archive_member,
            max_uncompressed_bytes=max_uncompressed_bytes,
            text_encoding=text_encoding,
        )
        rows = _iter_text_rows(
            stream,
            inner_format=inner_format,
            records_path=records_path,
            html_table_index=html_table_index,
            text_encoding=text_encoding,
            record_orientation=record_orientation,
            csv_header_row=csv_header_row,
        )
        position_file = (
            PurePosixPath(archive_member).name
            if data_format.startswith("zip_") and archive_member
            else file_name
        )
        seen_columns: set[str] = set()
        for row_number, row in enumerate(rows, start=1):
            if inner_format == "csv":
                if SHEET_POSITION_COLUMN in row:
                    raise HttpDatasetDataError(
                        f"dataset has a column named {SHEET_POSITION_COLUMN}, which Lodge reserves"
                    )
                row[SHEET_POSITION_COLUMN] = csv_sheet_position(
                    record_number=row_number, header_row=csv_header_row, file_name=position_file
                )
            if flatten_columns:
                row = _flatten_row(row, columns=flatten_columns, row_number=row_number)
            if source_row_number_column:
                if source_row_number_column in row:
                    raise HttpDatasetDataError(
                        "source_row_number_column collides with a source column: "
                        f"{source_row_number_column}"
                    )
                row[source_row_number_column] = str(row_number)
            if labels:
                for key, value in labels.items():
                    row.setdefault(key, value)
            seen_columns.update(str(column) for column in row)
            if row_filter is not None:
                if row_number == 1:
                    row_filter.require_column(row)
                if not row_filter.keeps(row):
                    continue
            _validate_primary_key(row, row_number=row_number, primary_key=primary_key)
            yield row
        missing = [column for column in required_columns if column not in seen_columns]
        if missing:
            raise HttpDatasetDataError(f"dataset is missing required columns: {', '.join(missing)}")


def _text_stream(
    stack: ExitStack,
    *,
    data: bytes,
    data_format: str,
    archive_member: str | None,
    max_uncompressed_bytes: int | None,
    text_encoding: str,
) -> tuple[TextIO, str]:
    binary_stream: Any = io.BytesIO(data)
    inner_format = data_format
    compressed = False
    if data_format.startswith("zip_"):
        if not archive_member:
            raise HttpDatasetDataError("archive_member is required for ZIP datasets")
        member_path = PurePosixPath(archive_member)
        if member_path.is_absolute() or ".." in member_path.parts:
            raise HttpDatasetDataError("archive_member must be a relative path without '..'")
        try:
            archive = stack.enter_context(zipfile.ZipFile(binary_stream))
            binary_stream = stack.enter_context(archive.open(archive_member))
        except (KeyError, zipfile.BadZipFile) as exc:
            raise HttpDatasetDataError(f"could not read ZIP member {archive_member!r}") from exc
        inner_format = data_format.removeprefix("zip_")
        compressed = True
    elif data_format.startswith("gzip_"):
        binary_stream = stack.enter_context(gzip.GzipFile(fileobj=binary_stream))
        inner_format = data_format.removeprefix("gzip_")
        compressed = True
    if compressed and max_uncompressed_bytes is not None:
        if max_uncompressed_bytes < 1:
            raise HttpDatasetDataError("max_uncompressed_bytes must be positive")
        binary_stream = stack.enter_context(
            io.BufferedReader(_BoundedBinaryReader(binary_stream, max_bytes=max_uncompressed_bytes))
        )
    text_stream = stack.enter_context(
        io.TextIOWrapper(
            binary_stream,
            encoding="utf-8-sig" if text_encoding == "utf-8" else text_encoding,
            newline="",
        )
    )
    return text_stream, inner_format


class _BoundedBinaryReader(io.RawIOBase):
    """Stop compressed source expansion at the configured snapshot byte budget."""

    def __init__(self, stream: Any, *, max_bytes: int) -> None:
        self._stream = stream
        self._max_bytes = max_bytes
        self._bytes_read = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        chunk = self._stream.read(len(buffer))
        self._bytes_read += len(chunk)
        if self._bytes_read > self._max_bytes:
            raise HttpDatasetDataError("decompressed dataset exceeds configured max_download_bytes")
        buffer[: len(chunk)] = chunk
        return len(chunk)


def _iter_text_rows(
    stream: TextIO,
    *,
    inner_format: str,
    records_path: str | None,
    html_table_index: int,
    text_encoding: str,
    record_orientation: str,
    csv_header_row: int = 0,
) -> Iterator[dict[str, Any]]:
    try:
        if inner_format == "csv":
            _skip_preamble(stream, csv_header_row)
            yield from (dict(row) for row in csv.DictReader(stream))
            return
        if inner_format == "jsonl":
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise HttpDatasetDataError(f"invalid JSON on line {line_number}") from exc
                if not isinstance(value, dict):
                    raise HttpDatasetDataError(f"JSONL line {line_number} is not an object")
                yield value
            return
        if inner_format == "json":
            try:
                value = json.load(stream)
            except json.JSONDecodeError as exc:
                raise HttpDatasetDataError("dataset contains invalid JSON") from exc
            # Rebind rather than name the selection separately: this generator
            # stays suspended for the whole stream, so a second local would
            # pin the entire parsed envelope until the last row is yielded.
            value = _select_json_records(value, records_path=records_path)
            if record_orientation == COLUMN_ORIENTATION:
                yield from _iter_columnar_rows(value)
                return
            if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
                raise HttpDatasetDataError(_row_selection_error(value))
            yield from value
            return
        if inner_format == "html_table":
            from backend.core.connectors.sources.http_dataset.html_table import (
                iter_html_table_rows,
            )

            yield from iter_html_table_rows(stream, table_index=html_table_index)
            return
    except UnicodeDecodeError as exc:
        raise HttpDatasetDataError(
            f"dataset bytes are not valid {text_encoding}; choose the source's declared encoding"
        ) from exc
    except (gzip.BadGzipFile, EOFError) as exc:
        raise HttpDatasetDataError("could not decompress GZIP dataset") from exc
    raise HttpDatasetDataError(f"unsupported data_format {inner_format!r}")


def _skip_preamble(stream: TextIO, header_row: int) -> None:
    """Discard the physical lines above a CSV's real header row.

    Report-style exports put a title, a date, and notes above the header; the
    header is then line ``header_row`` (0-based), not line 0.
    """
    for line_index in range(header_row):
        if not stream.readline():
            raise HttpDatasetDataError(
                f"csv_header_row is {header_row}, but the file ends after {line_index} lines"
            )


def _flatten_row(row: dict[str, Any], *, columns: list[str], row_number: int) -> dict[str, Any]:
    """Expand the named object columns into one column per nested key.

    APIs that answer with an attribute bag -- GeoJSON's ``properties``,
    Open-Meteo's ``current`` -- put every field an operator wants to map one
    level down. Without this the whole bag arrives as a single column, and a
    tabular ontology mapping cannot address ``mag`` or ``severity`` inside it.

    Flattening is named per column rather than applied by depth because the
    two nested values in the same row usually want opposite treatment: a
    GeoJSON row wants ``properties`` expanded into scalars and ``geometry``
    left whole, since splitting geometry into ``geometry_type`` and
    ``geometry_coordinates`` destroys the object the map reads.

    Anything still nested afterwards is emitted as compact JSON text. The
    DataTable schema records these columns as TEXT, so leaving a dict in place
    stores a value whose declared type is a lie and whose ``str()`` form is
    Python ``repr`` -- single-quoted, and rejected by every JSON and geometry
    reader downstream.
    """

    flattened: dict[str, Any] = {}

    def place(name: str, value: Any) -> None:
        if name in flattened:
            # Phrased from the surviving column rather than from whichever
            # side arrived second: either key order produces the same clash,
            # and naming "the bag I was flattening" is wrong when the plain
            # column is the one that landed last.
            raise HttpDatasetDataError(
                f"row {row_number}: column {name!r} is produced twice -- once "
                "from the row itself and once by flattening; rename the source "
                "column or drop its bag from flatten_columns"
            )
        flattened[name] = _json_text_if_nested(value, column=name, row_number=row_number)

    for key, value in row.items():
        name = str(key)
        if name in columns and isinstance(value, dict):
            for nested_key, nested_value in value.items():
                place(f"{name}{FLATTEN_SEPARATOR}{nested_key}", nested_value)
            continue
        place(name, value)
    return flattened


def _json_text_if_nested(value: Any, *, column: str, row_number: int) -> Any:
    """Serialise a still-nested value so the column is honestly text.

    ``allow_nan=False`` because Python's ``json.loads`` accepts the
    non-standard ``NaN`` / ``Infinity`` tokens and ``json.dumps`` re-emits them
    verbatim. A column holding ``{"a":NaN}`` is exactly as dishonest as the
    ``repr`` this function exists to prevent: it is not JSON, so every reader
    downstream rejects it, and a geometry carrying one silently stops being
    placeable instead of failing here where the column can be named.
    """

    if not isinstance(value, (dict, list)):
        return value
    try:
        return json.dumps(value, separators=(",", ":"), allow_nan=False)
    except ValueError as exc:
        raise HttpDatasetDataError(
            f"row {row_number}: column {column!r} holds a value JSON cannot "
            f"represent ({exc}); the source sent a non-standard number token"
        ) from exc


def _select_json_records(value: Any, *, records_path: str | None) -> Any:
    """Walk ``records_path``, where a segment is an object key or an array index.

    Both addressing modes are needed because APIs wrap their rows either way:
    the World Bank answers ``[metadata, rows]``, so the rows live at ``1``,
    while most REST APIs nest them under a key. Failing on the array form left
    those datasets unreachable, and the error named the segment without saying
    what was actually at that point in the payload.

    ``paging._dotted_get`` walks a dotted path too but deliberately refuses
    indices and returns None rather than raising: paging metadata is always
    key-addressed, and a typo there should not resolve to something plausible.
    The two are not meant to converge.
    """

    segments = [segment for segment in (records_path or "").split(".") if segment]
    for position, segment in enumerate(segments):
        location = f"after {'.'.join(segments[:position])}" if position else "at the payload root"
        if isinstance(value, dict):
            if segment not in value:
                raise HttpDatasetDataError(
                    f"records_path segment {segment!r} was not found; the object "
                    f"{location} has keys: {_key_preview(value)}"
                )
            value = value[segment]
        elif isinstance(value, list):
            index = int(segment) if _ARRAY_INDEX_RE.fullmatch(segment) else None
            if index is None:
                raise HttpDatasetDataError(
                    f"records_path segment {segment!r} is not an array index, but the "
                    f"value {location} is {_describe(value)}; use a 0-based index"
                )
            if not -len(value) <= index < len(value):
                raise HttpDatasetDataError(
                    f"records_path segment {segment!r} is out of range; the value "
                    f"{location} is {_describe(value)}"
                )
            value = value[index]
        else:
            raise HttpDatasetDataError(
                f"records_path segment {segment!r} cannot be read; the value "
                f"{location} is {_describe(value)}, not an object or array"
            )
    return value


def _iter_columnar_rows(selection: Any) -> Iterator[dict[str, Any]]:
    """Zip an object of parallel arrays into one row per index.

    Time-series APIs (Open-Meteo, and most statistical agencies) answer with a
    column per field rather than an object per row. Scalars sitting alongside
    the arrays describe the whole selection, so they repeat on every row rather
    than being dropped.
    """

    if not isinstance(selection, dict):
        raise HttpDatasetDataError(
            f'record_orientation "{COLUMN_ORIENTATION}" needs an object of parallel '
            f"arrays, but records_path selected {_describe(selection)}"
        )
    columns = {key: value for key, value in selection.items() if isinstance(value, list)}
    if not columns:
        raise HttpDatasetDataError(
            f'record_orientation "{COLUMN_ORIENTATION}" needs at least one '
            "array-valued column, but the selected object has none; keys: "
            f"{_key_preview(selection)}"
        )
    lengths = {len(value) for value in columns.values()}
    if len(lengths) > 1:
        raise HttpDatasetDataError(
            "columnar record selection has arrays of differing lengths, so rows "
            "cannot be aligned: "
            + _summarise([f"{key}={len(value)}" for key, value in columns.items()])
        )
    scalars = {key: value for key, value in selection.items() if not isinstance(value, list)}
    # Hoisted: the items view is rebuilt per row otherwise, and these payloads
    # can run to millions of rows.
    aligned = list(columns.items())
    for index in range(next(iter(lengths))):
        row = dict(scalars)
        for key, value in aligned:
            row[key] = value[index]
        yield row


def _row_selection_error(selection: Any) -> str:
    """Explain a rejected row selection, naming the fix when the shape is known."""

    message = (
        "JSON record selection must be an array of objects, but records_path "
        f"selected {_describe(selection)}"
    )
    if isinstance(selection, dict):
        columns = {key: value for key, value in selection.items() if isinstance(value, list)}
        if columns:
            return (
                f"{message} of parallel arrays; set record_orientation to "
                f'"{COLUMN_ORIENTATION}" to read it as rows. Columns: '
                f"{_key_preview(columns)}"
            )
    if isinstance(selection, list):
        offending = next(row for row in selection if not isinstance(row, dict))
        return f"{message} whose entries include {_describe(offending)}"
    return message


def _describe(value: Any) -> str:
    """A short, non-leaking description of a JSON value's shape."""

    if isinstance(value, dict):
        return "an object"
    if isinstance(value, list):
        return f"a {len(value)}-item array"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "a boolean"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, str):
        return "a string"
    return f"a {type(value).__name__}"


def _key_preview(value: dict[str, Any]) -> str:
    """Name the object's keys, summarising the tail of a very wide object."""

    return _summarise([str(key) for key in value])


def _summarise(labels: list[str]) -> str:
    """Join labels for an error message, capping how much payload shape it names.

    These strings are persisted on run and job rows, so an object keyed by
    thousands of record ids must not write thousands of them into a terminal
    error summary -- and must not put more of the payload than necessary in
    front of a reader who has project access but not the source credentials.
    """

    if not labels:
        return "(none)"
    if len(labels) <= _KEY_PREVIEW_LIMIT:
        return ", ".join(labels)
    shown = ", ".join(labels[:_KEY_PREVIEW_LIMIT])
    return f"{shown} (+{len(labels) - _KEY_PREVIEW_LIMIT} more)"


def _validate_primary_key(row: dict[str, Any], *, row_number: int, primary_key: list[str]) -> None:
    missing_keys = [
        column
        for column in primary_key
        if column not in row or row[column] is None or str(row[column]).strip() == ""
    ]
    if missing_keys:
        raise HttpDatasetDataError(
            f"dataset row {row_number} has empty primary key columns: {', '.join(missing_keys)}"
        )
