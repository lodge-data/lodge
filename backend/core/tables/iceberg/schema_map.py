"""Type mapping between Lodge's column vocabulary, PyArrow, and Iceberg.

Lodge stores a DataTable's schema as ``[{"name": str, "type": str}]`` where
``type`` is one of the PG-ish labels emitted by
``backend.core.tables.ingestion.column_schema._detect_pg_type`` (``BIGINT`` /
``DOUBLE PRECISION`` / ``BOOLEAN`` / ``TIMESTAMP`` / ``TEXT``) plus
``GEOMETRY`` for the spatial workspace. Iceberg tables are created from a
PyArrow schema and PyIceberg assigns stable field IDs, so this module is the
single place that decides how each Lodge type lands physically — the writer,
reader, and any migration all defer to it.

``GEOMETRY`` is stored as WKT text (the ingest path already normalises
geometry cells to WKT via ``_coerce_geometry_value``); the read path re-parses
with DuckDB ``ST_GeomFromText``. Iceberg's experimental geometry type is
deliberately not used — it isn't broadly supported by the DuckDB iceberg
reader yet, and round-tripping WKT-as-string preserves today's spatial
behaviour exactly.
"""

from __future__ import annotations

import pandas as pd
import pyarrow as pa

# Canonical Lodge column-type labels (mirror column_schema._detect_pg_type).
LODGE_BIGINT = "BIGINT"
LODGE_DOUBLE = "DOUBLE PRECISION"
LODGE_BOOLEAN = "BOOLEAN"
LODGE_TIMESTAMP = "TIMESTAMP"
LODGE_TEXT = "TEXT"
LODGE_GEOMETRY = "GEOMETRY"

# Microsecond UTC timestamps: Iceberg's timestamptz is microsecond precision,
# and the ingest override path already coerces timestamps to ISO-8601 UTC.
_ARROW_TIMESTAMP = pa.timestamp("us", tz="UTC")

_LODGE_TYPE_TO_ARROW: dict[str, pa.DataType] = {
    LODGE_BIGINT: pa.int64(),
    LODGE_DOUBLE: pa.float64(),
    LODGE_BOOLEAN: pa.bool_(),
    LODGE_TIMESTAMP: _ARROW_TIMESTAMP,
    LODGE_TEXT: pa.string(),
    LODGE_GEOMETRY: pa.string(),
}

# Forgiving aliases so a type string that drifted from the canonical label
# (operator overrides, connector-declared types) still maps to a sane Arrow
# type instead of silently falling through to TEXT. Anything unrecognised maps
# to TEXT, matching ``_detect_pg_type``'s own default.
_ALIASES: dict[str, str] = {
    "INT": LODGE_BIGINT,
    "INT2": LODGE_BIGINT,
    "INT4": LODGE_BIGINT,
    "INT8": LODGE_BIGINT,
    "INTEGER": LODGE_BIGINT,
    "SMALLINT": LODGE_BIGINT,
    "BIGINT": LODGE_BIGINT,
    "DOUBLE PRECISION": LODGE_DOUBLE,
    "DOUBLE": LODGE_DOUBLE,
    "FLOAT": LODGE_DOUBLE,
    "FLOAT4": LODGE_DOUBLE,
    "FLOAT8": LODGE_DOUBLE,
    "REAL": LODGE_DOUBLE,
    "NUMERIC": LODGE_DOUBLE,
    "DECIMAL": LODGE_DOUBLE,
    "BOOLEAN": LODGE_BOOLEAN,
    "BOOL": LODGE_BOOLEAN,
    "TIMESTAMP": LODGE_TIMESTAMP,
    "TIMESTAMPTZ": LODGE_TIMESTAMP,
    "TIMESTAMP WITH TIME ZONE": LODGE_TIMESTAMP,
    "DATETIME": LODGE_TIMESTAMP,
    "TEXT": LODGE_TEXT,
    "STRING": LODGE_TEXT,
    "VARCHAR": LODGE_TEXT,
    "CHAR": LODGE_TEXT,
    "GEOMETRY": LODGE_GEOMETRY,
    "GEOGRAPHY": LODGE_GEOMETRY,
}


def _canonical(lodge_type: str) -> str:
    return _ALIASES.get((lodge_type or "").strip().upper(), LODGE_TEXT)


def arrow_type_for(lodge_type: str) -> pa.DataType:
    """Map a Lodge column-type label to its PyArrow type. Unknown labels map
    to ``string`` (the same fallback ``_detect_pg_type`` uses)."""
    return _LODGE_TYPE_TO_ARROW[_canonical(lodge_type)]


def _column_pair(col: dict) -> tuple[str, str]:
    """Normalise a stored ``{"name", "type"}`` column dict to
    ``(name, type_label)``, defaulting a missing/blank type to TEXT."""
    return str(col["name"]), str(col.get("type") or LODGE_TEXT)


def arrow_schema_from_columns(columns: list) -> pa.Schema:
    """Build the PyArrow schema for an Iceberg table from Lodge's stored
    ``columns`` list. Every field is nullable — Lodge does not track per-column
    nullability, so the conservative choice keeps writes from rejecting nulls."""
    fields = [
        pa.field(name, arrow_type_for(ctype), nullable=True)
        for name, ctype in (_column_pair(c) for c in columns)
    ]
    return pa.schema(fields)


def _coerce_array(series: pd.Series, arrow_type: pa.DataType) -> pa.Array:
    """Coerce one pandas column to the target Arrow type, treating NaN/NaT/None
    as nulls. The declared schema wins over pandas inference so a column the
    operator typed as TEXT does not silently become an int when every value
    happens to be numeric."""
    if pa.types.is_string(arrow_type):
        # Covers TEXT + GEOMETRY (WKT) + any object column. pandas StringDtype
        # stringifies every non-null cell (so a column declared TEXT stays text
        # even when its values are numeric) and maps NaN/NaT/None to <NA>;
        # from_pandas turns <NA> into Arrow nulls. Vectorised — no per-cell
        # Python loop, which matters once the writer phase feeds large frames.
        return pa.array(series.astype("string"), type=pa.string(), from_pandas=True)
    if pa.types.is_timestamp(arrow_type):
        if pd.api.types.is_datetime64_any_dtype(series):
            tz = getattr(series.dtype, "tz", None)
            localized = series.dt.tz_localize("UTC") if tz is None else series.dt.tz_convert("UTC")
            return pa.array(localized, type=arrow_type, from_pandas=True)
        parsed = pd.to_datetime(series, utc=True, errors="coerce")
        return pa.array(parsed, type=arrow_type, from_pandas=True)
    # Numeric / boolean: from_pandas=True maps NaN -> null and accepts the
    # nullable pandas dtypes.
    return pa.array(series, type=arrow_type, from_pandas=True)


def dataframe_to_arrow(df: pd.DataFrame, columns: list) -> pa.Table:
    """Convert a DataFrame to a PyArrow table whose schema is dictated by
    Lodge's ``columns`` list (so it matches the Iceberg table schema for
    append/overwrite). Missing columns are materialised as all-null so a
    DataFrame that dropped a column still satisfies the declared schema."""
    schema = arrow_schema_from_columns(columns)
    arrays: list[pa.Array] = []
    for field in schema:
        if field.name in df.columns:
            arrays.append(_coerce_array(df[field.name], field.type))
        else:
            arrays.append(pa.nulls(len(df), type=field.type))
    return pa.Table.from_arrays(arrays, schema=schema)
