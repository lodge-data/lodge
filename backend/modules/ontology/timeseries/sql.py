"""SQL fragments shared by every reader of a time-series property ref.

A ref names a DataTable plus a timestamp column, a value column, and the
identity filter that selects one entity's rows. Turning those into DuckDB is
three decisions -- how an identifier is admitted, how a timestamp column becomes
an instant, and how the identity filter becomes a WHERE clause -- and all three
have to be answered identically by every reader.

They live here rather than in ``service.py`` because the track reader
(``track.py``) needs the same three and a second copy would drift: an identity
filter built one way in one reader and another way in the other selects
different rows for the same entity, which shows up as a scalar series and a
route that disagree about where an asset was, with nothing failing.

``TimeSeriesReadError`` is defined here for the same reason -- it is what
``_safe_identifier`` raises, so both readers must raise the same class for the
API layer's kind-routing to keep working.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime, timezone
from typing import Any

from backend.models.tables.data_tables import DataTable

# Identifier shape we'll stitch into a DuckDB query. The materializer pulls
# these from the DataTable's column list (which the validator has already
# verified exist), but we re-check at read time because the column could have
# been renamed in the source between materialize and query.
_SAFE_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# DataTable column types that DuckDB can compare/bucket as instants directly.
# Anything else declared as a timestamp_column is treated as a bare-year column
# and expanded at read time.
_TEMPORAL_COLUMN_TYPES = ("date", "time")


class TimeSeriesReadError(Exception):
    """Read failure with a machine-routable kind.

    kind: "bad_request" (caller-correctable), "not_found" (no such
    property on the entity), "gone" (backing table/snapshot missing),
    "query_failed" (engine error).
    """

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


def naive_utc_bound(value: datetime) -> datetime:
    """Bind an instant so DuckDB compares it against a column timestamp directly.

    ``timestamp_expression`` yields a naive TIMESTAMP: a real TIMESTAMP column is
    naive, and a TEXT column is TRY_CAST, which drops any UTC offset in the
    string. Binding the other side of the comparison as a timezone-AWARE
    datetime makes DuckDB reconcile the two through the session timezone, so
    ``ts <= as_of`` silently shifts by the server's local UTC offset.

    The symptom is an entity whose latest values are invisible: west of UTC the
    newest observations stayed hidden for hours after they were recorded, and
    the profile reported "0 recorded" while the rows sat in the table. Comparing
    naive UTC to naive UTC keeps both sides in the same frame.
    """
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def timestamp_expression(datatable: DataTable, ts_col: str) -> str:
    """The DuckDB expression that yields an instant for the ts column.

    A real DATE/TIMESTAMP column is used directly. A bare-year column
    (INTEGER/TEXT ``season``-style) expands to mid-year via
    ``make_timestamp`` so year-keyed series are readable without a
    schema change; mid-year matches ``year_probe_instant`` on the
    relationship valid-time side.
    """
    declared = ""
    for column in datatable.columns or []:
        if isinstance(column, dict) and column.get("name") == ts_col:
            declared = str(column.get("type") or "").lower()
            break
    if any(marker in declared for marker in _TEMPORAL_COLUMN_TYPES):
        return f"dt.{ts_col}"
    # Non-temporal declared type. Verified against DuckDB:
    # - TEXT ISO dates/datetimes -> TRY_CAST succeeds (pre-existing behavior)
    # - bare years (int or text) -> mid-year instant, matching
    #   year_probe_instant so series and relationship intervals agree
    # - garbage -> NULL, row excluded (empty-cell semantics)
    # - epoch numbers -> loud "Date out of range" (query_failed), never a
    #   silently empty series; declare the column as a timestamp or
    #   re-materialize to fix.
    from backend.modules.ontology.tabular_mapping.valid_time import (
        YEAR_PROBE_DAY,
        YEAR_PROBE_MONTH,
    )

    year_ts = (
        f"make_timestamp(TRY_CAST(dt.{ts_col} AS INTEGER), "
        f"{YEAR_PROBE_MONTH}, {YEAR_PROBE_DAY}, 0, 0, 0)"
    )
    return (
        f"COALESCE(TRY_CAST(dt.{ts_col} AS TIMESTAMP), "
        f"CASE WHEN TRY_CAST(dt.{ts_col} AS INTEGER) BETWEEN 1000 AND 9999 "
        f"THEN {year_ts} "
        f"ELSE make_timestamp(TRY_CAST(dt.{ts_col} AS INTEGER), 1, 1, 0, 0, 0) END)"
    )


def timestamp_normalizer(datatable: DataTable, ts_col: str) -> Callable[[Any], datetime | None]:
    """Python mirror of :func:`timestamp_expression`, for readers holding raw cells.

    The cache writer reads columns as Arrow rather than through DuckDB, so it
    sees the raw cell and has to reach the same instant the SQL would. If the
    two disagree, a cached series and a source read report different times for
    the same observation -- which is exactly the class of bug this module exists
    to prevent, so the pair is pinned by a test that runs both over the same
    inputs.

    Mirrors, in order: a declared temporal column passes through; an ISO string
    parses; a bare year (1000-9999) becomes the mid-year probe instant so
    year-keyed series agree with relationship valid time; any other integer
    becomes January 1; anything else is None and its row drops out, matching
    empty-cell semantics.
    """
    from backend.modules.ontology.tabular_mapping.valid_time import (
        YEAR_PROBE_DAY,
        YEAR_PROBE_MONTH,
    )

    declared = ""
    for column in datatable.columns or []:
        if isinstance(column, dict) and column.get("name") == ts_col:
            declared = str(column.get("type") or "").lower()
            break
    temporal = any(marker in declared for marker in _TEMPORAL_COLUMN_TYPES)

    def normalize(value: Any) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.replace(tzinfo=None) if value.tzinfo is not None else value
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day)
        if temporal:
            # Declared temporal but delivered as something else; fall through to
            # the same parsing the non-temporal branch does rather than guess.
            pass
        text_value = str(value).strip()
        if not text_value:
            return None
        try:
            parsed = datetime.fromisoformat(text_value.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
        if parsed is not None:
            return parsed.replace(tzinfo=None) if parsed.tzinfo is not None else parsed
        try:
            number = int(float(text_value))
        except ValueError:
            return None
        if 1000 <= number <= 9999:
            return datetime(number, YEAR_PROBE_MONTH, YEAR_PROBE_DAY)
        try:
            return datetime(number, 1, 1)
        except ValueError:
            # Out of range for a year, mirroring the SQL's loud failure rather
            # than inventing an instant.
            return None

    return normalize


def safe_identifier(name: str, *, kind: str) -> str:
    """Reject anything that is not a bare identifier.

    The materializer never writes weird column names into a ref, and
    tolerating them would force quote-escaping, which DuckDB does
    differently than Postgres and is easy to get wrong. Fail loudly
    rather than emit subtly wrong SQL.
    """
    if not _SAFE_IDENTIFIER_RE.fullmatch(name):
        raise TimeSeriesReadError(
            "query_failed",
            f"time-series ref has unsafe {kind} identifier {name!r}; "
            "re-materialize the mapping to fix.",
        )
    return name


def build_identity_where(identity_filter: dict[str, Any]) -> tuple[str, list[Any]]:
    """Translate the ref's ``identity_filter`` into a WHERE clause.

    Keys are column names (validated as identifiers); values are
    parameterized via DuckDB's ``?`` so identity strings originating in
    source data cannot smuggle SQL.
    """
    if not identity_filter:
        return "", []
    clauses: list[str] = []
    params: list[Any] = []
    for column, value in sorted(identity_filter.items()):
        safe = safe_identifier(column, kind="identity column")
        if value is None:
            clauses.append(f"dt.{safe} IS NULL")
        else:
            clauses.append(f"dt.{safe} = ?")
            params.append(value)
    return " AND ".join(clauses), params


def duckdb_utc_timestamp(value: datetime) -> datetime:
    """Bind a UTC instant to a timezone-naive DataTable timestamp.

    DuckDB converts timezone-aware Python datetimes to the host wall clock
    before comparing them with a naive TIMESTAMP. DataTable timestamps are
    normalized instants, so convert to UTC before removing the timezone.
    """

    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


__all__ = [
    "TimeSeriesReadError",
    "build_identity_where",
    "duckdb_utc_timestamp",
    "safe_identifier",
    "timestamp_expression",
]
