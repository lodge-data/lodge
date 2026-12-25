"""Column naming, typing, and schema override helpers for table ingest."""

from __future__ import annotations

import logging
import re
import uuid
from typing import Optional

import pandas as pd

from backend.core.geometry_values import parse_geometry_value

logger = logging.getLogger(__name__)


def sanitize_column_name(name: str) -> str:
    """The stored column name upload derives from a source header.

    Before deduplication: two headers that sanitize to the same name get
    ``_1``-style suffixes from :func:`deduplicate_sanitized_columns`.
    """

    name = re.sub(r"[^a-z0-9_]", "_", name.lower().strip())
    name = re.sub(r"_+", "_", name).strip("_")
    if not name or name[0].isdigit():
        name = "col_" + name
    return name[:63]


def _deduplicate_sanitized_column_name(
    base: str,
    seen: dict[str, int],
) -> str:
    if base not in seen:
        seen[base] = 0
        return base

    index = seen[base] + 1
    while True:
        suffix = f"_{index}"
        candidate = f"{base[: 63 - len(suffix)]}{suffix}"
        if candidate not in seen:
            seen[base] = index
            seen[candidate] = 0
            return candidate
        index += 1


def deduplicate_sanitized_columns(columns: list[str]) -> list[str]:
    """Make already-sanitized column names globally unique."""

    seen: dict[str, int] = {}
    return [_deduplicate_sanitized_column_name(str(column), seen) for column in columns]


def sanitize_and_deduplicate_columns(raw_columns: list[str]) -> list[str]:
    """Sanitize each column name and make duplicates unique by suffixing."""

    return deduplicate_sanitized_columns([sanitize_column_name(str(col)) for col in raw_columns])


def _detect_pg_type(series: pd.Series) -> str:
    """Map a pandas dtype to a Postgres type."""

    dtype = series.dtype
    if pd.api.types.is_integer_dtype(dtype):
        return "BIGINT"
    if pd.api.types.is_float_dtype(dtype):
        return "DOUBLE PRECISION"
    if pd.api.types.is_bool_dtype(dtype):
        return "BOOLEAN"
    if pd.api.types.is_datetime64_any_dtype(dtype):
        return "TIMESTAMP"
    return "TEXT"


def _duplicate_column_names(columns: pd.Index) -> list[str]:
    duplicated = columns[columns.duplicated()].unique()
    return [str(column) for column in duplicated]


INTERNAL_ROW_ID_COLUMN = "__row_id"
INTERNAL_MANAGED_CELL_FINGERPRINTS_COLUMN = "__lodge_managed_cell_fingerprints"
INTERNAL_PROVIDER_EVIDENCE_REFS_COLUMN = "__lodge_provider_evidence_refs"
# Per-row access tuple id (text uuid). NULL means the row is open to everyone who
# can read the table. See :mod:`backend.core.tables.access`.
INTERNAL_ACCESS_TUPLE_COLUMN = "__lodge_access_tuple"
INTERNAL_ACCESS_SOURCES_COLUMN = "__lodge_access_sources"
# Per-row JSON: the input rows a derived row was built from, as
# {"n": count, "rows": [[table_id, transaction_id, row_id], ...]}, or
# {"untraced": reason} when the producer could not trace them.
INTERNAL_ROW_SOURCES_COLUMN = "__lodge_row_sources"
# Per-row JSON on a table synced from a spreadsheet: where the row sits in it,
# as {"row": 1-based row, "col": 1-based first column, "gid": tab id or null}.
INTERNAL_SHEET_POSITION_COLUMN = "__lodge_sheet_position"


INTERNAL_COLUMN_NAMES = frozenset(
    {
        INTERNAL_ROW_ID_COLUMN,
        INTERNAL_MANAGED_CELL_FINGERPRINTS_COLUMN,
        INTERNAL_PROVIDER_EVIDENCE_REFS_COLUMN,
        INTERNAL_ACCESS_TUPLE_COLUMN,
        INTERNAL_ACCESS_SOURCES_COLUMN,
        INTERNAL_ROW_SOURCES_COLUMN,
        INTERNAL_SHEET_POSITION_COLUMN,
    }
)


def is_internal_column(name: str) -> bool:
    """Whether ``name`` is a Lodge-internal column hidden from user-visible listings."""
    return name in INTERNAL_COLUMN_NAMES


def source_columns_as_user_data(columns: list[str]) -> list[str]:
    """Source column names, with any spelled like a Lodge column made a user column.

    A source column named ``__row_id`` or ``__lodge_access_tuple`` must not
    set a row's identity or who may read it, so it is sanitized like any
    header (``row_id``). Every other name is kept, and a renamed column takes
    a suffix instead of displacing a real column of the same name.
    """
    seen = {column: 0 for column in columns if not is_internal_column(column)}
    return [
        _deduplicate_sanitized_column_name(sanitize_column_name(column), seen)
        if is_internal_column(column)
        else column
        for column in columns
    ]


def user_column_mismatch(
    registered_columns: list[dict] | None, incoming_columns: list[str]
) -> str | None:
    """Describe how incoming user columns differ from a table's, or ``None``.

    Appends and content replacements both require the same user column set
    (any order). Anything else fails loudly: silently unioning or dropping
    columns would corrupt every downstream reader and mapping.
    """

    existing = {c["name"] for c in (registered_columns or []) if not is_internal_column(c["name"])}
    incoming = {c for c in incoming_columns if not is_internal_column(c)}
    if incoming == existing:
        return None
    missing = sorted(existing - incoming)
    extra = sorted(incoming - existing)
    return "; ".join(
        part
        for part in (
            f"missing columns {missing}" if missing else "",
            f"unexpected columns {extra}" if extra else "",
        )
        if part
    )


def with_row_ids(df: pd.DataFrame) -> pd.DataFrame:
    """``df`` with a Lodge-internal ``__row_id`` on every row, written as TEXT
    into the snapshot alongside the user columns. A row is named by it in
    lineage (``__lodge_row_sources``) and in cross-workspace joins.

    Ids a caller already set (transforms that preserve row identity) are kept
    only when they are a clean set of unique non-empty strings. Anything else
    (duplicates, nulls, non-strings) is replaced with fresh UUID4s: partial
    trust would let a buggy transform produce a table whose row ids collide.
    """
    # A shallow copy: the caller's frame is never changed, and no cell data
    # is duplicated for a frame that already carries clean ids.
    df = df.copy(deep=False)
    if _has_clean_row_ids(df):
        return df
    df[INTERNAL_ROW_ID_COLUMN] = [str(uuid.uuid4()) for _ in range(len(df))]
    return df


def _has_clean_row_ids(df: pd.DataFrame) -> bool:
    if INTERNAL_ROW_ID_COLUMN not in df.columns:
        return False
    existing = df[INTERNAL_ROW_ID_COLUMN]
    if len(existing) == 0:
        return True
    return (
        pd.api.types.infer_dtype(existing, skipna=False) == "string"
        and bool(existing.str.len().gt(0).all())
        and existing.nunique() == len(existing)
    )


def declare_row_id_column(schema_snapshot: list[dict]) -> list[dict]:
    """``schema_snapshot`` declaring ``__row_id`` as the text column it is."""
    if any(
        isinstance(column, dict) and column.get("name") == INTERNAL_ROW_ID_COLUMN
        for column in schema_snapshot
    ):
        return schema_snapshot
    return [*schema_snapshot, {"name": INTERNAL_ROW_ID_COLUMN, "type": "TEXT"}]


def declares_row_ids(columns: object) -> bool:
    """Whether a table's declared columns include ``__row_id``."""
    return isinstance(columns, list) and any(
        isinstance(column, dict) and column.get("name") == INTERNAL_ROW_ID_COLUMN
        for column in columns
    )


def table_keeps_row_ids(columns: object, *, connector_config_id: object) -> bool:
    """Whether rows written to a table carry ``__row_id``.

    A table that declares the column does. So does every connector table:
    each is created with row ids, and a commit replaces the declared columns
    with its own schema, so a sync written before syncs carried ids dropped
    the declaration while the table still needs ids for its trails.
    """
    return connector_config_id is not None or declares_row_ids(columns)


def rows_with_table_row_ids(
    keeps_row_ids: bool,
    df: pd.DataFrame,
    schema_snapshot: list[dict],
    *,
    already_written: bool,
) -> tuple[pd.DataFrame, list[dict]]:
    """The rows and schema an append or upsert commits to a table.

    A table that keeps row ids (see :func:`table_keeps_row_ids`) names each
    row by them: transforms record their source rows by id, so a row
    written without one drops out of every trail built on the table. New and
    upserted rows get fresh ids, as Iceberg upserts do; a trail reads each id
    in the snapshot that held it. ``already_written`` is for a staged blob,
    which carries the ids it was written with: only the schema is declared.
    """
    if not keeps_row_ids:
        return df, schema_snapshot
    if not already_written:
        df = with_row_ids(df)
    return df, declare_row_id_column(schema_snapshot)


def build_schema_snapshot(df: pd.DataFrame) -> list[dict[str, str]]:
    """Build the ``[{"name": col, "type": pg_type}]`` transaction schema shape."""

    return [{"name": str(c), "type": _detect_pg_type(df[c])} for c in df.columns]


def _coerce_geometry_value(value: object) -> Optional[str]:
    """Validate a GEOMETRY-column cell and return WKT or None.

    The parse, the accepted forms and the size ceiling are
    ``core/geometry_values``: a CSV column ingested as GEOMETRY and an entity
    property bound as a geometry are routinely the same data, so a second
    reading of "is this a geometry" would let the table store what the map
    refuses. ``require_shapely=False`` is the one thing this caller decides
    differently -- a missing shapely degrades the cell to NULL rather than
    failing an unrelated pipeline.

    The NaN test stays here because it is a pandas fact about a missing cell,
    not a fact about geometries.
    """

    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    geometry = parse_geometry_value(value, require_shapely=False)
    return None if geometry is None else str(geometry.wkt)


ALLOWED_OVERRIDE_TYPES = frozenset(
    {"BIGINT", "DOUBLE PRECISION", "BOOLEAN", "TIMESTAMP", "TEXT", "GEOMETRY"}
)


def _coerce_series_to_type(series: pd.Series, pg_type: str) -> Optional[pd.Series]:
    """Try to cast ``series`` so the data matches ``pg_type``."""

    if pg_type == "BIGINT":
        numeric = pd.to_numeric(series, errors="coerce")
        coerced = pd.Series(
            [None if pd.isna(v) else int(v) for v in numeric],
            index=numeric.index,
            dtype=object,
        )
    elif pg_type == "DOUBLE PRECISION":
        numeric = pd.to_numeric(series, errors="coerce")
        coerced = pd.Series(
            [None if pd.isna(v) else float(v) for v in numeric],
            index=numeric.index,
            dtype=object,
        )
    elif pg_type == "BOOLEAN":
        truthy = {"true", "t", "1", "yes", "y"}
        falsy = {"false", "f", "0", "no", "n"}
        as_str = series.astype(str).str.strip().str.lower()
        coerced = pd.Series(
            [True if v in truthy else (False if v in falsy else None) for v in as_str],
            index=series.index,
            dtype=object,
        )
    elif pg_type == "TIMESTAMP":
        ts = pd.to_datetime(series, errors="coerce", utc=True)
        coerced = pd.Series(
            [None if pd.isna(v) else v.isoformat() for v in ts],
            index=ts.index,
            dtype=object,
        )
    elif pg_type == "TEXT":
        coerced = pd.Series(
            [None if pd.isna(v) else str(v) for v in series],
            index=series.index,
            dtype=object,
        )
    elif pg_type == "GEOMETRY":
        coerced = pd.Series(
            [_coerce_geometry_value(v) for v in series],
            index=series.index,
            dtype=object,
        )
    else:
        return None

    null_mask = pd.Series([v is None for v in coerced], index=coerced.index)
    if len(series) > 0 and null_mask.all() and not series.isna().all():
        return None
    return coerced


def _apply_schema_overrides(
    df: pd.DataFrame,
    overrides: Optional[dict],
) -> tuple[pd.DataFrame, dict]:
    """Apply column -> Postgres type overrides to a DataFrame copy."""

    if not overrides:
        return df, {}
    out = df.copy()
    applied: dict = {}
    for col_name, requested in overrides.items():
        if col_name not in out.columns:
            logger.warning("schema override skipped: column %r not in frame", col_name)
            continue
        if requested not in ALLOWED_OVERRIDE_TYPES:
            logger.warning(
                "schema override skipped: type %r not in allowlist for column %r",
                requested,
                col_name,
            )
            continue
        coerced = _coerce_series_to_type(out[col_name], requested)
        if coerced is None:
            logger.warning(
                "schema override skipped: cast to %r emptied column %r; falling back to inference",
                requested,
                col_name,
            )
            continue
        out[col_name] = coerced
        applied[col_name] = requested
    return out, applied
