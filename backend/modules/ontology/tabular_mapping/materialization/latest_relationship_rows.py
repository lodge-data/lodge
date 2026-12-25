"""Latest-row selection for single-valued relationships of multi-row mappings.

A time-series or aggregate mapping projects one entity from many source rows,
and every row names that entity's relationship targets. For a relationship
type that is single-valued from the source side (``many_to_one`` or
``one_to_one``), two rows of the same entity that name different targets for
the same valid interval are two versions of one fact, not two facts: a daily
snapshot feed that swaps a game's home and away teams must leave the game with
the newer snapshot's home team, not with both.

This module decides, before any edge is written, which source rows are
superseded for such a relationship. Rows compete inside one partition of
(relationship mapping, entity identity, valid interval) and the latest row
wins, ordered exactly like the ``latest`` time-series property shadow: the
mapping's shared observation timestamp first, with a tie (or no timestamp)
going to the later row in source order. A row competes only when it names a
complete target identity and its interval is readable, so a blank or
malformed cell never erases a real target, matching how the shadow skips
empty values.

The selection is staged in a disk-backed SQLite file inside a scratch
reservation, so a source with millions of observations holds only the
superseded positions in memory. Mappings with one row per entity, and
mappings without a single-valued relationship type, never reach the scan.
"""

from __future__ import annotations

import json
import math
import sqlite3
import tempfile
import uuid
from collections.abc import Iterable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlmodel import Session

from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.relationship_types.crud import list_relationship_types
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _identity_values
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    relationship_source_value_sets,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
    reserve_scratch,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow import (
    _order_key,
)
from backend.modules.ontology.tabular_mapping.valid_time import (
    relationship_edge_interval,
    relationship_interval_columns,
)

SINGLE_VALUED_CARDINALITIES = frozenset({"many_to_one", "one_to_one"})

# A missing stamp ranks below every real one, including the unparseable stamps
# ``_order_key`` already ranks lowest, so it can never win a latest-value race.
_MISSING_STAMP_KEY: tuple[int, float, str] = (-2, 0.0, "")
_INSERT_PAGE = 10_000
_PROBE_EVERY_ROWS = 5_000
_BYTES_PER_CANDIDATE = 192
_MIN_SCRATCH_BYTES = 16 * 1024 * 1024
_MAX_SCRATCH_BYTES = 4 * 1024**3
_FREE_RESERVE_BYTES = 256 * 1024 * 1024

# Rank every competing row inside its partition. The winner is rank 1; every
# other row of the partition is superseded. ``position`` breaks ties, so the
# later source row wins exactly as the ``latest`` shadow keeps the later row.
LATEST_ROW_RANK_SQL = (
    "row_number() OVER (PARTITION BY {partition} "
    "ORDER BY order_group DESC, order_value DESC, order_text DESC, position DESC)"
)


class LatestRowSelectionCapacityError(RuntimeError):
    """The single-valued relationship selection exceeded its scratch reservation."""


@dataclass(frozen=True)
class LatestRowSelection:
    """Source positions whose single-valued relationship targets are superseded."""

    superseded: Mapping[int, frozenset[int]] = field(default_factory=dict)

    def keeps(self, ordinal: int, position: int) -> bool:
        positions = self.superseded.get(ordinal)
        return positions is None or position not in positions

    def superseded_positions(self, ordinal: int) -> frozenset[int]:
        return self.superseded.get(ordinal, frozenset())


EMPTY_SELECTION = LatestRowSelection()


def single_valued_relationship_types(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    names: Iterable[str],
) -> frozenset[str]:
    """Names among ``names`` whose registry cardinality is single-valued from the source."""

    wanted = set(names)
    if not wanted:
        return frozenset()
    return frozenset(
        definition.name
        for definition in list_relationship_types(
            session, tenant_id=tenant_id, project_id=project_id
        )
        if definition.name in wanted and definition.cardinality in SINGLE_VALUED_CARDINALITIES
    )


def single_valued_ordinals(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    validation: MappingValidation,
    resolved: Sequence[_ResolvedRelationshipMapping],
) -> frozenset[int]:
    """Resolved relationship mappings whose rows must compete for one target.

    Only mappings that relate every source row can name two targets for one
    entity, so a one-row-per-entity mapping skips the registry lookup too.
    """

    if not validation.relationships_from_every_source_row or not resolved:
        return frozenset()
    single = single_valued_relationship_types(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        names={str(item.relationship["relationship_type"]) for item in resolved},
    )
    return frozenset(
        ordinal
        for ordinal, item in enumerate(resolved)
        if str(item.relationship["relationship_type"]) in single
    )


def latest_row_order_key(
    validation: MappingValidation, row: Mapping[str, Any]
) -> tuple[int, float, str]:
    """The ``latest`` shadow's order key for one row's observation timestamp."""

    column = validation.time_series_timestamp_column
    if column is None:
        return _MISSING_STAMP_KEY
    stamp = row.get(column)
    if stamp is None or stamp == "":
        return _MISSING_STAMP_KEY
    return _order_key(stamp)


def latest_row_selection(
    session: Session,
    rows: RowSource,
    *,
    mapping: TabularOntologyMapping,
    validation: MappingValidation,
    resolved: Sequence[_ResolvedRelationshipMapping],
) -> LatestRowSelection:
    """The superseded single-valued rows of one relationship pass's source."""

    if not validation.relationships_from_every_source_row or not resolved:
        return EMPTY_SELECTION
    ordinals = single_valued_ordinals(
        session,
        project_id=mapping.project_id,
        tenant_id=mapping.tenant_id,
        validation=validation,
        resolved=resolved,
    )
    return select_latest_relationship_rows(
        rows, validation=validation, resolved=resolved, ordinals=ordinals
    )


def _is_blank(value: Any) -> bool:
    if value is None or value == "":
        return True
    return isinstance(value, float) and not math.isfinite(value)


def _names_a_target(rel: dict[str, Any], row: Mapping[str, Any], position: int) -> bool:
    try:
        value_sets = relationship_source_value_sets(rel, row=row, row_index=position)
    except RowDataError:
        return False
    return any(not any(_is_blank(value) for value in values) for values in value_sets)


def _row_interval(
    item: _ResolvedRelationshipMapping,
    validation: MappingValidation,
    row: dict[str, Any],
) -> tuple[str | None, str | None]:
    """The interval this row's edge carries, as the edge writers compute it.

    Join-form intervals live on the join rows rather than the source row, so
    a join-form relationship competes per entity: the latest source row's join
    key decides the targets, and every interval those join rows carry is kept.
    """

    rel = item.relationship
    if rel.get("join_table_id"):
        return None, None
    valid_from, valid_to = relationship_edge_interval(rel, validation, row)
    return (
        None if valid_from is None else valid_from.isoformat(),
        None if valid_to is None else valid_to.isoformat(),
    )


def _scan_columns(
    validation: MappingValidation,
    resolved: Sequence[_ResolvedRelationshipMapping],
    ordinals: Iterable[int],
) -> list[str]:
    columns = list(validation.identity_columns)
    for ordinal in ordinals:
        rel = resolved[ordinal].relationship
        columns.extend(str(column) for column in rel["source_columns"])
        if not rel.get("join_table_id"):
            columns.extend(relationship_interval_columns(rel))
    if validation.time_series_timestamp_column:
        columns.append(validation.time_series_timestamp_column)
    return list(dict.fromkeys(columns))


def _candidates(
    rows: RowSource,
    *,
    validation: MappingValidation,
    resolved: Sequence[_ResolvedRelationshipMapping],
    ordinals: Sequence[int],
) -> Iterable[tuple[Any, ...]]:
    columns = _scan_columns(validation, resolved, ordinals)
    for position, values in enumerate(rows.iter_columns(columns)):
        if position % _PROBE_EVERY_ROWS == 0:
            rows.probe()
        row = dict(zip(columns, values))
        try:
            identities = _identity_values(
                row,
                validation.identity_columns,
                allow_blank_values=validation.allow_blank_identity_values,
            )
        except RowDataError:
            continue
        identity = json.dumps(
            list(identities.values()), separators=(",", ":"), default=str, sort_keys=True
        )
        order_group, order_value, order_text = latest_row_order_key(validation, row)
        for ordinal in ordinals:
            item = resolved[ordinal]
            if not _names_a_target(item.relationship, row, position):
                continue
            try:
                valid_from, valid_to = _row_interval(item, validation, row)
            except RowDataError:
                continue
            yield (
                ordinal,
                identity,
                valid_from,
                valid_to,
                order_group,
                order_value,
                order_text,
                position,
            )


def select_latest_relationship_rows(
    rows: RowSource,
    *,
    validation: MappingValidation,
    resolved: Sequence[_ResolvedRelationshipMapping],
    ordinals: frozenset[int],
) -> LatestRowSelection:
    """Return the source positions each single-valued relationship must skip."""

    if not ordinals or rows.count <= 1:
        return EMPTY_SELECTION
    ordered = sorted(ordinals)
    superseded: dict[int, set[int]] = {}
    desired = min(
        _MAX_SCRATCH_BYTES,
        max(_MIN_SCRATCH_BYTES, rows.count * len(ordered) * _BYTES_PER_CANDIDATE),
    )
    with tempfile.TemporaryDirectory(prefix="lodge-latest-relationship-rows-") as temporary:
        root = Path(temporary)
        reservation = reserve_scratch(
            root.parent,
            scratch=root,
            desired_bytes=desired,
            minimum_bytes=_MIN_SCRATCH_BYTES,
            free_reserve_bytes=_FREE_RESERVE_BYTES,
        )
        try:
            with closing(sqlite3.connect(root / "latest.sqlite")) as db:
                _configure(db, reservation.limit_bytes)
                _stage(
                    db,
                    _candidates(rows, validation=validation, resolved=resolved, ordinals=ordered),
                )
                rank = LATEST_ROW_RANK_SQL.format(
                    partition="ordinal, identity, valid_from, valid_to"
                )
                cursor = db.execute(
                    f"SELECT ordinal, position FROM (SELECT ordinal, position, {rank} AS rank "
                    "FROM candidates) WHERE rank > 1"
                )
                while page := cursor.fetchmany(_INSERT_PAGE):
                    rows.probe()
                    for ordinal, position in page:
                        superseded.setdefault(int(ordinal), set()).add(int(position))
        except sqlite3.OperationalError as exc:
            if "full" in str(exc).lower():
                raise LatestRowSelectionCapacityError(
                    "single-valued relationship selection exceeded its scratch reservation"
                ) from exc
            raise
        finally:
            reservation.release()
    if not superseded:
        return EMPTY_SELECTION
    rows.record_event(
        "runtime.relationship_latest_row_superseded",
        items=sum(len(positions) for positions in superseded.values()),
    )
    return LatestRowSelection(
        {ordinal: frozenset(positions) for ordinal, positions in superseded.items()}
    )


def _configure(db: sqlite3.Connection, limit_bytes: int) -> None:
    db.execute("PRAGMA synchronous=OFF")
    db.execute("PRAGMA journal_mode=OFF")
    db.execute("PRAGMA page_size=4096")
    db.execute(f"PRAGMA max_page_count={max(1, limit_bytes // 4096)}")
    db.execute("PRAGMA cache_size=-8192")
    db.execute("PRAGMA temp_store=FILE")
    db.execute(
        "CREATE TABLE candidates(ordinal INTEGER, identity TEXT, valid_from TEXT, "
        "valid_to TEXT, order_group INTEGER, order_value REAL, order_text TEXT, "
        "position INTEGER)"
    )


def _stage(db: sqlite3.Connection, candidates: Iterable[tuple[Any, ...]]) -> None:
    page: list[tuple[Any, ...]] = []
    for candidate in candidates:
        page.append(candidate)
        if len(page) >= _INSERT_PAGE:
            db.executemany("INSERT INTO candidates VALUES (?,?,?,?,?,?,?,?)", page)
            page.clear()
    if page:
        db.executemany("INSERT INTO candidates VALUES (?,?,?,?,?,?,?,?)", page)
    db.commit()


__all__ = [
    "EMPTY_SELECTION",
    "LATEST_ROW_RANK_SQL",
    "SINGLE_VALUED_CARDINALITIES",
    "LatestRowSelection",
    "LatestRowSelectionCapacityError",
    "latest_row_order_key",
    "latest_row_selection",
    "select_latest_relationship_rows",
    "single_valued_ordinals",
    "single_valued_relationship_types",
]
