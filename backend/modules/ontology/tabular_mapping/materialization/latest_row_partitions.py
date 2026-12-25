"""Latest-row ranking SQL and its identity-hash-partitioned over-capacity form.

The single-statement ranking stacks per-identity windows under a global
``row_number() OVER (ORDER BY first_identity_ordinal)``. DuckDB cannot spill
that combination, so a high-cardinality source exhausts the native grant
("could not allocate block ... 416.0 MiB used") even with a temp directory.
The partitioned form ranks one identity-hash partition per statement and
orders the winners in a separate statement; each of those spills on its own.
"""

from __future__ import annotations

from collections.abc import Sequence
from math import ceil

from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionCapacityError,
    NativeReductionStore,
    is_duckdb_out_of_memory,
    quote,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

ORDINAL = "__lodge_prepare_ordinal"
OUTPUT_POSITION = "__lodge_selected_output_position"
_FIRST_NONNULL_ORDINAL = "__lodge_first_nonnull_ordinal"
_FIRST_NONNULL_IS_NAN = "__lodge_first_nonnull_is_nan"
_MAX_PARTITIONS = 1 << 12

JOINED_GATHER_SQL = f"""
                CREATE TABLE lodge_selected_rows AS
                SELECT selected.{quote(OUTPUT_POSITION)},
                       source.* EXCLUDE ({quote(ORDINAL)})
                FROM lodge_source AS source
                INNER JOIN lodge_selected_positions AS selected
                    ON source.{quote(ORDINAL)} = selected.{quote(ORDINAL)}
                ORDER BY selected.{quote(OUTPUT_POSITION)}
                """
#: Rows already carry their output position (``register_selected_arrow_source``
#: with ``carry_output_positions``). DuckDB cannot spill a hash join over an
#: Arrow stream of unknown size, so an identity-sized selection sorts only.
JOIN_FREE_GATHER_SQL = f"""
                CREATE TABLE lodge_selected_rows AS
                SELECT {quote(OUTPUT_POSITION)},
                       * EXCLUDE ({quote(ORDINAL)}, {quote(OUTPUT_POSITION)})
                FROM lodge_source
                ORDER BY {quote(OUTPUT_POSITION)}
                """


def fits_smaller(error: BaseException) -> bool:
    """Failures a smaller working set can avoid: DuckDB OOM or the scratch cap."""

    return isinstance(error, NativeReductionCapacityError) or is_duckdb_out_of_memory(error)


def identity_partition(store: NativeReductionStore, column: str) -> str:
    """Match Python tuple equality, including distinct NaN objects and ±0."""

    expression = quote(column)
    kind = store.column_type(column)
    if kind in {"FLOAT", "DOUBLE"}:
        return (
            f"CASE WHEN isnan({expression}) THEN 'nan:' || cast({quote(ORDINAL)} AS VARCHAR) "
            f"WHEN {expression} = 0 THEN 'number:0' ELSE 'number:' || to_json({expression}) END"
        )
    return expression


def identity_partition_key(
    store: NativeReductionStore,
    identity_columns: Sequence[str],
    *,
    preserve_invalid_rows: bool,
) -> str:
    columns = [identity_partition(store, column) for column in identity_columns]
    if preserve_invalid_rows:
        invalid = " OR ".join(
            f"{quote(column)} IS NULL OR CAST({quote(column)} AS VARCHAR) = ''"
            for column in identity_columns
        )
        columns.insert(0, f"CASE WHEN ({invalid}) THEN {quote(ORDINAL)} END")
    return ", ".join(columns)


def ranked_sql(
    store: NativeReductionStore,
    identity_columns: Sequence[str],
    recency_column: str | None,
    *,
    prefer_last: bool = False,
    preserve_invalid_rows: bool = False,
    source_relation: str = "lodge_source",
) -> str:
    """``WITH ... ranked AS (...)``: per-identity first ordinal and representative rank."""

    partition = identity_partition_key(
        store, identity_columns, preserve_invalid_rows=preserve_invalid_rows
    )
    preference = f"{quote(ORDINAL)} {'DESC' if prefer_last else 'ASC'}"
    preparation_ctes = ""
    if recency_column is not None:
        preference = f"{quote(recency_column)} DESC NULLS LAST, {quote(ORDINAL)} ASC"
        if store.column_type(recency_column) in {"FLOAT", "DOUBLE"}:
            recency = quote(recency_column)
            ordinal = quote(ORDINAL)
            first_nonnull = quote(_FIRST_NONNULL_ORDINAL)
            first_is_nan = quote(_FIRST_NONNULL_IS_NAN)
            preparation_ctes = f"""
                annotated AS (
                    SELECT *, min(CASE WHEN {recency} IS NOT NULL THEN {ordinal} END)
                        OVER (PARTITION BY {partition}) AS {first_nonnull}
                    FROM {source_relation}
                ),
                flagged AS (
                    SELECT *, coalesce(max(CASE
                        WHEN {ordinal} = {first_nonnull} AND isnan({recency}) THEN 1
                        ELSE 0 END) OVER (PARTITION BY {partition}), 0)
                        AS {first_is_nan}
                    FROM annotated
                ),
                """
            source_relation = "flagged"
            # Python's streaming reducer becomes permanently pinned when
            # the first non-null value is NaN; later numeric values do not
            # compare greater than NaN. Otherwise NaN candidates never win.
            preference = (
                f"CASE WHEN {first_is_nan} = 1 AND {ordinal} = {first_nonnull} "
                f"THEN 0 WHEN {first_is_nan} = 1 THEN 1 ELSE 0 END ASC, "
                f"CASE WHEN {first_is_nan} = 0 AND NOT isnan({recency}) "
                f"THEN {recency} END DESC NULLS LAST, {ordinal} ASC"
            )
    return f"""
            WITH {preparation_ctes}ranked AS (
                SELECT *, min({quote(ORDINAL)}) OVER identity AS first_identity_ordinal,
                       row_number() OVER (
                           PARTITION BY {partition} ORDER BY {preference}
                       ) AS representative_rank
                FROM {source_relation}
                WINDOW identity AS (PARTITION BY {partition})
            )"""


def select_positions_partitioned(
    store: NativeReductionStore,
    source: RowSource,
    identity_columns: Sequence[str],
    recency_column: str | None,
    *,
    prefer_last: bool = False,
    preserve_invalid_rows: bool = False,
) -> None:
    """Build ordinal-ordered ``lodge_selected_positions`` one hash partition at a time.

    Every row of an identity hashes to the same partition, so each partition's
    windows see complete identities and choose exactly the representatives the
    single-statement ranking chooses. A partition that still does not fit is
    split in two by the next hash bit.
    """

    store.execute("DROP TABLE IF EXISTS lodge_selected_positions")
    store.recycle_connection()
    key = identity_partition_key(
        store, identity_columns, preserve_invalid_rows=preserve_invalid_rows
    )
    store.execute(
        f"CREATE TABLE lodge_selected_candidates "
        f"({quote(ORDINAL)} BIGINT, first_identity_ordinal BIGINT)"
    )
    # Start with partitions whose encoded input is about one DuckDB grant;
    # splitting corrects an estimate that proves optimistic.
    wanted = max(2, ceil(store.actual_source_encoded_bytes / max(1, store.memory_limit_bytes)))
    modulus = min(_MAX_PARTITIONS, 1 << (wanted - 1).bit_length())
    pending = [(modulus, residue) for residue in reversed(range(modulus))]
    while pending:
        modulus, residue = pending.pop()
        partition = (
            f"(SELECT * FROM lodge_source WHERE hash({key}) % {modulus} = {residue}) "
            "AS lodge_partition"
        )
        try:
            store.execute(
                "INSERT INTO lodge_selected_candidates "
                + ranked_sql(
                    store,
                    identity_columns,
                    recency_column,
                    prefer_last=prefer_last,
                    preserve_invalid_rows=preserve_invalid_rows,
                    source_relation=partition,
                )
                + f"""
            SELECT {quote(ORDINAL)}, first_identity_ordinal
            FROM ranked WHERE representative_rank = 1
            """
            )
        except Exception as exc:
            if not fits_smaller(exc):
                raise
            if modulus >= _MAX_PARTITIONS:
                raise NativeReductionCapacityError(
                    f"latest-row partition {residue}/{modulus} does not fit: {exc}"
                ) from exc
            # A failed statement rolls back, so the partition restarts clean.
            store.recycle_connection()
            source.record_event("runtime.native_latest_partition_split", items=1)
            pending += [(modulus * 2, residue + modulus), (modulus * 2, residue)]
            continue
        source.record_event("runtime.native_latest_partition_reduced", items=1)
    order_positions_by_ordinal(
        store,
        f"""
        SELECT row_number() OVER (ORDER BY first_identity_ordinal) - 1
                   AS {quote(OUTPUT_POSITION)},
               {quote(ORDINAL)}
        FROM lodge_selected_candidates
        """,
    )
    store.execute("DROP TABLE lodge_selected_candidates")


def order_positions_by_ordinal(
    store: NativeReductionStore, positions: str = "SELECT * FROM lodge_selected_positions"
) -> None:
    """(Re)write ``lodge_selected_positions`` stored in ascending ordinal order.

    The join-free gather then scans it in order while it feeds rows, with no
    sort state pinned beside the gather's own sort.
    """

    store.execute("SET preserve_insertion_order = true")
    try:
        store.execute(
            f"CREATE TABLE lodge_selected_positions_ordered AS "
            f"SELECT * FROM ({positions}) ORDER BY {quote(ORDINAL)}"
        )
    finally:
        store.execute("SET preserve_insertion_order = false")
    store.execute("DROP TABLE IF EXISTS lodge_selected_positions")
    store.execute("ALTER TABLE lodge_selected_positions_ordered RENAME TO lodge_selected_positions")


__all__ = [
    "JOINED_GATHER_SQL",
    "JOIN_FREE_GATHER_SQL",
    "ORDINAL",
    "OUTPUT_POSITION",
    "fits_smaller",
    "identity_partition",
    "order_positions_by_ordinal",
    "ranked_sql",
    "select_positions_partitioned",
]
