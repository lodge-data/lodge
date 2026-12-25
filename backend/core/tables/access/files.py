"""Per-file access summaries recorded beside each stored data file.

A writer that stamps ``__lodge_access_tuple`` records which tuples the file
holds in the file's ``metadata_json``. Readers use the summary only to skip
files nothing in them is visible in and to keep position arithmetic cheap for
files they may read whole. Row filtering never depends on it: a batch that
carries the column is always masked.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
from backend.core.tables.ingestion.column_schema import INTERNAL_ACCESS_SOURCES_COLUMN

if TYPE_CHECKING:
    import pyarrow as pa

FILE_ACCESS_KEY = "access"
# A file whose rows spread over more tuples than this records only that the set
# is large; readers then treat it as mixed and mask every batch.
MAX_RECORDED_TUPLES = 1_024


@dataclass(frozen=True)
class FileAccess:
    tuples: frozenset[str] | None
    has_open_rows: bool

    def as_metadata(self) -> dict[str, Any]:
        return {
            "tuples": None if self.tuples is None else sorted(self.tuples),
            "open_rows": self.has_open_rows,
        }


def file_access(data_file: Any) -> FileAccess | None:
    """The recorded summary, or None when the file has no access summary."""
    raw = (getattr(data_file, "metadata_json", None) or {}).get(FILE_ACCESS_KEY)
    return parse_file_access(raw)


def parse_file_access(raw: Mapping[str, Any] | None) -> FileAccess | None:
    if not raw:
        return None
    tuples = raw.get("tuples")
    return FileAccess(
        None if tuples is None else frozenset(str(value).lower() for value in tuples),
        bool(raw.get("open_rows", True)),
    )


def declare_access_column(schema_snapshot: list[dict], frame: Any) -> list[dict]:
    """``schema_snapshot`` plus the tuple column when ``frame`` carries it.

    The column is part of the table's declared schema so every storage engine
    keeps it, as the engines write exactly the declared columns."""
    known = {column.get("name") for column in schema_snapshot}
    return [
        *schema_snapshot,
        *(
            {"name": name, "type": "TEXT"}
            for name in (ACCESS_TUPLE_COLUMN, INTERNAL_ACCESS_SOURCES_COLUMN)
            if name in frame.columns and name not in known
        ),
    ]


def summarize_frame(frame: Any) -> FileAccess | None:
    """Summarize a DataFrame about to be written, including an explicitly open file."""
    if ACCESS_TUPLE_COLUMN not in frame.columns:
        return FileAccess(frozenset(), True)
    import pyarrow as pa

    column = pa.array(frame[ACCESS_TUPLE_COLUMN], type=pa.string(), from_pandas=True)
    return summarize_tuple_column(pa.table({ACCESS_TUPLE_COLUMN: column}))


def summarize_tuple_column(table: "pa.Table") -> FileAccess | None:
    """Summarize a table about to be written, including an explicitly open file."""
    import pyarrow.compute as _compute

    pc: Any = _compute

    if ACCESS_TUPLE_COLUMN not in table.column_names:
        return FileAccess(frozenset(), True)
    column = table.column(ACCESS_TUPLE_COLUMN)
    distinct = pc.unique(column)
    has_open = bool(pc.any(pc.is_null(distinct)).as_py()) if len(distinct) else False
    values = [value for value in distinct.to_pylist() if value is not None]
    if len(values) > MAX_RECORDED_TUPLES:
        return FileAccess(None, has_open)
    return FileAccess(frozenset(str(value).lower() for value in values), has_open)
