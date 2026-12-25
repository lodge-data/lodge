"""Spill-backed join-table relationship targets.

The join form maps ``source.key -> join.source_key`` and
``join.target_key -> target identity``. Python retains the established key,
identity, and valid-time normalization semantics; bounded Arrow batches hand
rows to DuckDB for deduplication, interval union, joining, and ordered paging.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization.target_cursor import (
    JoinTargetCursor,
)
from backend.modules.ontology.tabular_mapping.materialization.target_scratch import (
    JoinTargetScratch,
)
from backend.modules.ontology.tabular_mapping.materialization.target_store_rows import (
    JOIN_ROW_FIELDS as _JOIN_ROW_FIELDS,
)
from backend.modules.ontology.tabular_mapping.materialization.target_store_rows import (
    MATCH_FIELDS as _MATCH_FIELDS,
)
from backend.modules.ontology.tabular_mapping.materialization.target_store_rows import (
    SOURCE_KEY_FIELDS as _SOURCE_KEY_FIELDS,
)
from backend.modules.ontology.tabular_mapping.materialization.target_store_rows import (
    RelationshipSpec as _RelationshipSpec,
)
from backend.modules.ontology.tabular_mapping.materialization.target_store_rows import (
    collapse_integral as _collapse_integral,
)
from backend.modules.ontology.tabular_mapping.materialization.target_store_rows import (
    identity_json_and_hash as _identity_json_and_hash,
)
from backend.modules.ontology.tabular_mapping.materialization.target_store_rows import (
    insert_arrow_rows,
    join_match_key,
)
from backend.modules.ontology.tabular_mapping.materialization.target_store_rows import (
    join_key_text as _join_key_text,
)
from backend.modules.ontology.tabular_mapping.materialization.target_store_rows import (
    to_micros as _to_micros,
)
from backend.modules.ontology.tabular_mapping.valid_time import (
    relationship_interval_columns,
    relationship_interval_signature,
    relationship_valid_interval,
)

if TYPE_CHECKING:
    import duckdb

    from backend.modules.ontology.tabular_mapping.common import _ResolvedRelationshipMapping

# Source rows per cursor page. A page holds every match for this many
# consecutive source rows, so the Python working set is bounded by the page
# span times the fan-out, never by the table.
SOURCE_ROWS_PER_PAGE = 4_096
# Normalized rows buffered in Python before they are handed to DuckDB as one
# Arrow batch.
_INSERT_BATCH_ROWS = 65_536
# DuckDB spills past this to its scratch directory instead of growing the
# process; the join tables and matches live there, not in Python.
_DUCKDB_MEMORY_LIMIT = "256MB"
_DUCKDB_MIN_MEMORY_MB = 64
_DUCKDB_MAX_TEMP_SIZE = "16GB"

# Compatibility for the independent Python reference used by contract tests.
_join_match_key = join_match_key


def _memory_limit_mb(value: str) -> int:
    normalized = value.strip().upper()
    if normalized.endswith("GB"):
        return int(normalized[:-2]) * 1024
    if normalized.endswith("MB"):
        return int(normalized[:-2])
    raise ValueError(f"unsupported DuckDB memory limit {value!r}")


class JoinTargetStore:
    """One DuckDB scratch database holding every join relationship of a run."""

    def __init__(self, relationships: dict[int, dict[str, Any]]) -> None:
        import duckdb

        memory_mb = _memory_limit_mb(_DUCKDB_MEMORY_LIMIT)
        if memory_mb < _DUCKDB_MIN_MEMORY_MB:
            raise MappingValidationError(
                "relationship join target resolution requires at least "
                f"{_DUCKDB_MIN_MEMORY_MB}MB of DuckDB working memory"
            )
        self._specs = {
            rel_index: _RelationshipSpec(rel_index, rel) for rel_index, rel in relationships.items()
        }
        self._scratch = JoinTargetScratch()
        scratch = Path(self._scratch.name)
        self._con: duckdb.DuckDBPyConnection | None = duckdb.connect(str(scratch / "join.duckdb"))
        con = self._con
        spill = str(scratch / "spill").replace("'", "''")
        con.execute(f"SET temp_directory = '{spill}'")
        con.execute(f"SET memory_limit = '{_DUCKDB_MEMORY_LIMIT}'")
        con.execute(f"SET max_temp_directory_size = '{_DUCKDB_MAX_TEMP_SIZE}'")
        # This scratch lane has explicit ordinals and ORDER BY clauses, so
        # DuckDB does not need insertion-order buffers. One execution thread
        # also keeps hash/sort work inside the configured memory envelope.
        con.execute("SET preserve_insertion_order = false")
        con.execute("SET threads = 1")
        con.execute("SET enable_external_access = false")
        con.execute(
            "CREATE TABLE join_rows ("
            "rel_index INTEGER, ordinal BIGINT, join_key TEXT, identity_hash TEXT, "
            "identity_json TEXT, valid_from_us BIGINT, valid_to_us BIGINT)"
        )
        con.execute("CREATE TABLE source_keys (rel_index INTEGER, row_index BIGINT, join_key TEXT)")
        con.execute(
            "CREATE TABLE target_entities ("
            "rel_index INTEGER, identity_hash TEXT, entity_id TEXT, "
            "project_id TEXT, tenant_id TEXT)"
        )
        self._join_buffer: list[tuple[Any, ...]] = []
        self._source_buffer: list[tuple[int, int, str]] = []
        self._input_snapshots: dict[str, str | None] = {}
        self._join_ordinal = 0
        self._built = False
        self._cancellation_probe: Callable[[], None] | None = None

    @property
    def connection(self) -> duckdb.DuckDBPyConnection:
        if self._con is None:
            raise RuntimeError("join target store is closed")
        return self._con

    @property
    def specs(self) -> dict[int, _RelationshipSpec]:
        return self._specs

    @property
    def input_snapshots(self) -> dict[str, str | None]:
        return dict(self._input_snapshots)

    def record_input_snapshot(self, datatable_id: Any, snapshot_token: str | None) -> None:
        self._input_snapshots[str(datatable_id)] = snapshot_token

    def add_join_rows(self, rel_indexes: list[int], join_rows: list[dict[str, Any]]) -> None:
        """Normalize one batch of join-table rows for every relationship on it.

        A blank join-source value or a blank target identity value drops the
        row for that relationship, exactly as the Python resolver did.
        """
        specs = [self._specs[rel_index] for rel_index in rel_indexes]
        for join_row in join_rows:
            ordinal = self._join_ordinal
            self._join_ordinal += 1
            for spec in specs:
                source_values = [join_row.get(column) for column in spec.join_source_columns]
                identity = {
                    target_col: _collapse_integral(join_row.get(join_col))
                    for join_col, target_col in zip(spec.join_target_columns, spec.target_columns)
                }
                if any(value in (None, "") for value in source_values) or any(
                    value in (None, "") for value in identity.values()
                ):
                    continue
                valid_from = valid_to = None
                if spec.has_interval:
                    valid_from, valid_to = relationship_valid_interval(
                        spec.rel,
                        join_row,
                        idx_label=spec.join_row_label,
                    )
                identity_json, identity_hash = _identity_json_and_hash(identity)
                self._join_buffer.append(
                    (
                        spec.rel_index,
                        ordinal,
                        _join_key_text(source_values),
                        identity_hash,
                        identity_json,
                        _to_micros(valid_from),
                        _to_micros(valid_to),
                    )
                )
        if len(self._join_buffer) >= _INSERT_BATCH_ROWS:
            self._flush_join_rows()

    def add_join_column_rows(
        self,
        rel_indexes: list[int],
        columns: list[str],
        rows: list[tuple[Any, ...]],
    ) -> None:
        """Normalize one narrow Arrow batch without constructing row dicts.

        Relationships with the same join shape share normalization and hashing;
        only their small ``rel_index`` row is duplicated for the DuckDB join.
        """

        positions = {column: index for index, column in enumerate(columns)}
        # Relationships share a plan only when their interval signature (date
        # columns, fixed dates, mode) matches too, so one interval serves all.
        plans: dict[
            tuple[tuple[str, ...], tuple[tuple[str, str], ...], tuple[Any, ...]],
            list[_RelationshipSpec],
        ] = {}
        for rel_index in rel_indexes:
            spec = self._specs[rel_index]
            plan = (
                tuple(spec.join_source_columns),
                tuple(zip(spec.join_target_columns, spec.target_columns)),
                relationship_interval_signature(spec.rel),
            )
            plans.setdefault(plan, []).append(spec)

        for values in rows:
            ordinal = self._join_ordinal
            self._join_ordinal += 1
            for (source_columns, target_pairs, _interval), specs in plans.items():
                source_values = [values[positions[column]] for column in source_columns]
                identity = {
                    target_column: _collapse_integral(values[positions[join_column]])
                    for join_column, target_column in target_pairs
                }
                if any(value in (None, "") for value in source_values) or any(
                    value in (None, "") for value in identity.values()
                ):
                    continue
                from_value = to_value = None
                if specs[0].has_interval:
                    interval_row = {
                        column: values[positions[column]]
                        for column in relationship_interval_columns(specs[0].rel)
                    }
                    from_value, to_value = relationship_valid_interval(
                        specs[0].rel,
                        interval_row,
                        idx_label=specs[0].join_row_label,
                    )
                identity_json, identity_hash = _identity_json_and_hash(identity)
                join_key = _join_key_text(source_values)
                self._join_buffer.extend(
                    (
                        spec.rel_index,
                        ordinal,
                        join_key,
                        identity_hash,
                        identity_json,
                        _to_micros(from_value),
                        _to_micros(to_value),
                    )
                    for spec in specs
                )
            if len(self._join_buffer) >= _INSERT_BATCH_ROWS:
                self._flush_join_rows()

    def add_source_row(self, row_index: int, row: dict[str, Any]) -> None:
        """Record the join key of one source row for every join relationship."""
        for spec in self._specs.values():
            source_values = [row.get(column) for column in spec.source_columns]
            if any(value in (None, "") for value in source_values):
                continue
            self._source_buffer.append((spec.rel_index, row_index, _join_key_text(source_values)))
        if len(self._source_buffer) >= _INSERT_BATCH_ROWS:
            self._flush_source_keys()

    def add_source_key(self, rel_indexes: list[int], row_index: int, values: list[Any]) -> None:
        """Record one normalized source key for relationships sharing columns."""

        if any(value in (None, "") for value in values):
            return
        join_key = _join_key_text(values)
        self._source_buffer.extend((rel_index, row_index, join_key) for rel_index in rel_indexes)
        if len(self._source_buffer) >= _INSERT_BATCH_ROWS:
            self._flush_source_keys()

    def build(self, *, cancellation_probe: Callable[[], None] | None = None) -> None:
        """Run the join once and keep the matches sorted by source row."""
        self._flush_join_rows()
        self._flush_source_keys()
        con = self.connection
        self._scratch.execute_guarded(
            con,
            """
            CREATE TABLE matched AS
            WITH targets AS (
                SELECT
                    rel_index,
                    join_key,
                    identity_hash,
                    identity_json,
                    ordinal AS first_ordinal,
                    CASE
                        WHEN count(*) FILTER (WHERE valid_from_us IS NULL) OVER target_window > 0
                        THEN NULL
                        ELSE min(valid_from_us) OVER target_window
                    END AS valid_from_us,
                    CASE
                        WHEN count(*) FILTER (WHERE valid_to_us IS NULL) OVER target_window > 0
                        THEN NULL
                        ELSE max(valid_to_us) OVER target_window
                    END AS valid_to_us,
                    row_number() OVER target_window AS target_rank
                FROM join_rows
                WINDOW target_window AS (
                    PARTITION BY rel_index, join_key, identity_hash
                    ORDER BY ordinal
                    ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING
                )
            )
            SELECT
                s.rel_index,
                s.row_index,
                t.first_ordinal,
                t.identity_hash,
                t.identity_json,
                t.valid_from_us,
                t.valid_to_us
            FROM source_keys s
            JOIN targets t ON t.rel_index = s.rel_index
                          AND t.join_key = s.join_key
                          AND t.target_rank = 1
            ORDER BY rel_index, row_index, first_ordinal
            """,
            cancellation_probe=cancellation_probe,
        )
        self._scratch.execute_guarded(con, "DROP TABLE join_rows")
        self._scratch.execute_guarded(con, "DROP TABLE source_keys")
        self._finish_match_indexes(cancellation_probe=cancellation_probe)

    def _finish_match_indexes(
        self, *, cancellation_probe: Callable[[], None] | None = None
    ) -> None:
        con = self.connection
        cancellation_probe = cancellation_probe or self._cancellation_probe
        self._scratch.execute_guarded(
            con,
            "CREATE INDEX matched_by_row ON matched (rel_index, row_index)",
            cancellation_probe=cancellation_probe,
        )
        self._scratch.execute_guarded(
            con,
            "CREATE UNIQUE INDEX target_entity_by_identity "
            "ON target_entities (rel_index, identity_hash)",
            cancellation_probe=cancellation_probe,
        )
        self._built = True

    def set_cancellation_probe(self, probe: Callable[[], None] | None) -> None:
        self._cancellation_probe = probe

    def match_count(self) -> int:
        if not self._built:
            raise RuntimeError("join target store has not been built")
        return int(self.execute_guarded("SELECT count(*) FROM matched").fetchone()[0])

    def match_batches(self, *, batch_size: int) -> Iterator[list[tuple[Any, ...]]]:
        """Stream the exact pre-hydration result in deterministic order."""

        if not self._built:
            raise RuntimeError("join target store has not been built")
        result = self.execute_guarded(
            """
            SELECT rel_index, row_index, first_ordinal, identity_hash,
                   identity_json, valid_from_us, valid_to_us
            FROM matched
            ORDER BY rel_index, row_index, first_ordinal
            """
        )
        while batch := self.fetchmany_guarded(result, batch_size):
            yield batch

    def load_prepared_matches(
        self,
        pages: Iterable[Sequence[tuple[Any, ...]]],
        *,
        page_loaded: Callable[[float, int], None] | None = None,
    ) -> int:
        """Restore exact matches; mutable endpoint hydration still runs afterward."""

        if self._built:
            raise RuntimeError("join target store has already been built")
        con = self.connection
        self._scratch.execute_guarded(con, "DROP TABLE join_rows")
        self._scratch.execute_guarded(con, "DROP TABLE source_keys")
        self._scratch.execute_guarded(
            con,
            """
            CREATE TABLE matched (
                rel_index INTEGER,
                row_index BIGINT,
                first_ordinal BIGINT,
                identity_hash TEXT,
                identity_json TEXT,
                valid_from_us BIGINT,
                valid_to_us BIGINT
            )
            """,
        )
        loaded = 0
        for page in pages:
            rows = list(page)
            if not rows:
                continue
            from backend.modules.ontology.tabular_mapping.materialization.progress import (
                start_stage,
            )

            started = start_stage()
            insert_arrow_rows(self, "matched", _MATCH_FIELDS, rows)
            if page_loaded is not None:
                page_loaded(started, len(rows))
            loaded += len(rows)
        self._finish_match_indexes()
        return loaded

    def execute_guarded(self, sql: str, parameters: Any = None) -> Any:
        return self._scratch.execute_guarded(
            self.connection,
            sql,
            parameters,
            cancellation_probe=self._cancellation_probe,
        )

    def fetchmany_guarded(self, result: Any, size: int) -> list[Any]:
        return self._scratch.call_guarded(
            self.connection,
            lambda: result.fetchmany(size),
            cancellation_probe=self._cancellation_probe,
        )

    def cursor(self, rel_index: int) -> JoinTargetCursor:
        if not self._built:
            raise RuntimeError("join target store has not been built")
        return JoinTargetCursor(
            self,
            self._specs[rel_index],
            page_size=SOURCE_ROWS_PER_PAGE,
        )

    def close(self) -> None:
        if self._con is not None:
            self._con.close()
            self._con = None
        self._scratch.cleanup()

    def _flush_join_rows(self) -> None:
        if not self._join_buffer:
            return
        insert_arrow_rows(self, "join_rows", _JOIN_ROW_FIELDS, self._join_buffer)
        self._join_buffer = []

    def _flush_source_keys(self) -> None:
        if not self._source_buffer:
            return
        insert_arrow_rows(self, "source_keys", _SOURCE_KEY_FIELDS, self._source_buffer)
        self._source_buffer = []


def close_relationship_target_resolvers(resolved: list[_ResolvedRelationshipMapping]) -> None:
    """Release the scratch database behind a run's spill-backed cursors."""
    stores = {
        id(rel.join_targets.store): rel.join_targets.store
        for rel in resolved
        if rel.join_targets is not None
    }
    for store in stores.values():
        store.close()


__all__ = [
    "SOURCE_ROWS_PER_PAGE",
    "JoinTargetCursor",
    "JoinTargetStore",
    "close_relationship_target_resolvers",
]
