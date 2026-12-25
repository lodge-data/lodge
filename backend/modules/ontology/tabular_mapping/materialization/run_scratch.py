"""Postgres ledgers for cross-batch state that must not grow worker memory.

Each batch flushes seen keys, entity refs, relationship state, and deferred
edges into three run-keyed tables. Readers then ask bounded questions instead
of retaining run-sized Python collections.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import bindparam, func, select, text
from sqlmodel import Session, col

from backend.core.io.postgres_copy import copy_insert_mapping_rows
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationPreparedRow,
    TabularMaterializationRunDeferredEdge,
    TabularMaterializationRunEntity,
    TabularMaterializationRunKey,
)
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.common import _EntityEndpointRef
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import (
    KIND_AFFECTED_ENTITY_ID,
    KIND_AFFECTED_ROW_KEY,
    KIND_AFFECTED_SOURCE_REF_ID,
)
from backend.modules.ontology.tabular_mapping.materialization.entity_windows import (
    EntityScope,
    durable_entity_id_windows,
    durable_entity_scope,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch_key_staging import (
    stage_key_sets,
)

#: Row keys the run produced an entity for (or tried to: a row that fails
#: after its key is known still counts as seen, so stale cleanup leaves its
#: prior entity alone).
KIND_ENTITY_KEY = "entity_key"
KIND_RELATIONSHIP_KEY = "relationship_key"
KIND_ASSERTION_ID = "assertion_id"
KIND_CONTRIBUTION_ID = "contribution_id"
#: Every edge id the run touched; ``is_new`` marks the ones it created.
KIND_RELATIONSHIP_ID = "relationship_id"
#: ``from:to:type`` of every edge whose valid-time interval the run stamped.
KIND_STAMPED_EDGE = "stamped_edge"
KIND_TIME_SERIES_REF = "time_series_ref"
#: Aggregate source identities whose entity did not materialize. Kept so the
#: relationship pass reports one failure per identity without a run-sized set.
KIND_UNMATERIALIZED_ROW = "unmaterialized_row"
#: One per (source row, relationship type, target identity) the run could not
#: resolve, so a replayed or resumed row is counted once.
KIND_UNRESOLVED_TARGET = "unresolved_target"

KEY_KINDS = frozenset(
    {
        KIND_AFFECTED_ROW_KEY,
        KIND_AFFECTED_ENTITY_ID,
        KIND_AFFECTED_SOURCE_REF_ID,
        KIND_ENTITY_KEY,
        KIND_RELATIONSHIP_KEY,
        KIND_ASSERTION_ID,
        KIND_CONTRIBUTION_ID,
        KIND_RELATIONSHIP_ID,
        KIND_STAMPED_EDGE,
        KIND_TIME_SERIES_REF,
        KIND_UNMATERIALIZED_ROW,
        KIND_UNRESOLVED_TARGET,
    }
)

#: Rows per lookup/insert statement and per keyset page.
WINDOW = 5_000

_ENTITY_COLUMNS = (
    "run_id",
    "generation",
    "ordinal",
    "row_key",
    "entity_id",
    "contribution_id",
    "identity_filter_key",
    "identity_filter",
    "is_new",
    "compiled_existing",
    "changed",
    "property_purged",
)
_DEFERRED_COLUMNS = (
    "run_id",
    "generation",
    "ordinal",
    "mapping_ordinal",
    "target_row_key",
    "payload",
)


def stamped_edge_key(from_id: uuid.UUID, to_id: uuid.UUID, relationship_type: str) -> str:
    return f"{from_id}:{to_id}:{relationship_type}"


@dataclass(frozen=True, slots=True)
class RunEntityRef:
    """What a row key resolves to once the run has materialized it."""

    entity: _EntityEndpointRef | None
    contribution_id: uuid.UUID
    is_new: bool


def _chunks(values: Iterable[Any], size: int) -> Iterator[list[Any]]:
    chunk: list[Any] = []
    for value in values:
        chunk.append(value)
        if len(chunk) >= size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk


class RunScratch:
    """Reads and writes of one run's scratch ledgers."""

    def __init__(
        self,
        session: Session,
        *,
        run_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        tenant_id: uuid.UUID | None = None,
        generation: uuid.UUID | None = None,
    ) -> None:
        if session.get_bind().dialect.name != "postgresql":
            raise RuntimeError("tabular materialization scratch ledgers require PostgreSQL")
        self.session = session
        self.run_id = run_id
        self.generation = generation or uuid.uuid4()
        self.project_id = project_id
        self.tenant_id = tenant_id

    # ------------------------------------------------------------------ lifecycle
    def start_new_generation(self) -> None:
        """Abandon the current ledger in O(1); the bounded reaper removes it."""

        self.generation = uuid.uuid4()

    def clear(self) -> None:
        for model in (
            TabularMaterializationRunEntity,
            TabularMaterializationRunKey,
            TabularMaterializationRunDeferredEdge,
            TabularMaterializationPreparedRow,
        ):
            self.session.execute(
                text(
                    f"DELETE FROM {model.__tablename__} "
                    "WHERE run_id = :run_id AND generation = :generation"
                ),
                {"run_id": self.run_id, "generation": self.generation},
            )
        self.session.execute(
            text(
                "DELETE FROM tabular_materialization_run_relationship_observations "
                "WHERE run_id = :run_id AND generation = :generation"
            ),
            {"run_id": self.run_id, "generation": self.generation},
        )

    # -------------------------------------------------------------------- writes
    def write_entities(self, rows: Sequence[Mapping[str, Any]]) -> None:
        """COPY window rows already carrying ``ordinal`` and the flag columns."""

        if not rows:
            return
        copy_insert_mapping_rows(
            self.session,
            table_name=TabularMaterializationRunEntity.__tablename__,
            column_names=_ENTITY_COLUMNS,
            rows=(
                {
                    **row,
                    "run_id": self.run_id,
                    "generation": self.generation,
                    "identity_filter_key": row.get("identity_filter_key"),
                    "identity_filter": row.get("identity_filter"),
                }
                for row in rows
            ),
            json_columns=("identity_filter",),
        )

    def write_keys(
        self,
        kind: str,
        entries: Mapping[str, bool],
    ) -> set[str]:
        """Add set members; return the ones the run had not seen before."""

        return self.write_key_sets({kind: entries}).get(kind, set())

    def write_key_sets(
        self,
        entries_by_kind: Mapping[str, Mapping[str, bool]],
    ) -> dict[str, set[str]]:
        """Stage all window key kinds with one COPY and one conflict insert."""

        return stage_key_sets(
            self.session,
            run_id=self.run_id,
            generation=self.generation,
            entries_by_kind=entries_by_kind,
            allowed_kinds=KEY_KINDS,
        )

    def write_deferred_edges(self, rows: Sequence[Mapping[str, Any]]) -> None:
        if not rows:
            return
        copy_insert_mapping_rows(
            self.session,
            table_name=TabularMaterializationRunDeferredEdge.__tablename__,
            column_names=_DEFERRED_COLUMNS,
            rows=({**row, "run_id": self.run_id, "generation": self.generation} for row in rows),
            json_columns=("payload",),
        )

    def mark_property_purged(self, entity_ids: Sequence[uuid.UUID]) -> None:
        for chunk in _chunks(entity_ids, WINDOW):
            self.session.execute(
                text(
                    "UPDATE tabular_materialization_run_entities SET property_purged = true "
                    "WHERE run_id = :run_id AND generation = :generation "
                    "AND entity_id IN :entity_ids"
                ).bindparams(bindparam("entity_ids", expanding=True)),
                {
                    "run_id": self.run_id,
                    "generation": self.generation,
                    "entity_ids": chunk,
                },
            )

    # --------------------------------------------------------------------- reads
    def entity_refs(self, row_keys: Iterable[str]) -> dict[str, RunEntityRef]:
        """Latest materialized entity per row key, for the keys given."""

        refs: dict[str, RunEntityRef] = {}
        entity = TabularMaterializationRunEntity
        for chunk in _chunks(set(row_keys), WINDOW):
            stmt = (
                select(
                    col(entity.row_key),
                    col(entity.entity_id),
                    col(entity.contribution_id),
                    col(entity.is_new),
                )
                .where(col(entity.run_id) == self.run_id)
                .where(col(entity.generation) == self.generation)
                .where(col(entity.row_key).in_(chunk))
                .distinct(col(entity.row_key))
                .order_by(col(entity.row_key), col(entity.ordinal).desc())
            )
            for (
                row_key,
                entity_id,
                contribution_id,
                is_new,
            ) in self.session.execute(stmt):
                project_id, tenant_id = self._run_scope()
                refs[row_key] = RunEntityRef(
                    entity=_EntityEndpointRef(
                        id=entity_id, project_id=project_id, tenant_id=tenant_id
                    ),
                    contribution_id=contribution_id,
                    is_new=is_new,
                )
        return refs

    def _run_scope(self) -> tuple[uuid.UUID, uuid.UUID | None]:
        if self.project_id is None:
            scope = self.session.execute(
                select(
                    col(TabularOntologyMaterializationRun.project_id),
                    col(TabularOntologyMaterializationRun.tenant_id),
                ).where(col(TabularOntologyMaterializationRun.id) == self.run_id)
            ).one()
            self.project_id, self.tenant_id = scope
        assert self.project_id is not None
        return self.project_id, self.tenant_id

    def new_entity_ids(self, entity_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
        found: set[uuid.UUID] = set()
        entity = TabularMaterializationRunEntity
        for chunk in _chunks(entity_ids, WINDOW):
            stmt = (
                select(col(entity.entity_id))
                .where(col(entity.run_id) == self.run_id)
                .where(col(entity.generation) == self.generation)
                .where(col(entity.is_new).is_(True))
                .where(col(entity.entity_id).in_(chunk))
            )
            found.update(self.session.execute(stmt).scalars())
        return found

    def has_keys(self, kind: str, keys: Iterable[str]) -> set[str]:
        requested = set(keys)
        present: set[str] = set()
        key_model = TabularMaterializationRunKey
        for chunk in _chunks(requested, WINDOW):
            stmt = (
                select(col(key_model.key))
                .where(col(key_model.run_id) == self.run_id)
                .where(col(key_model.generation) == self.generation)
                .where(col(key_model.kind) == kind)
                .where(col(key_model.key).in_(chunk))
            )
            present.update(self.session.execute(stmt).scalars())
        if kind in {KIND_RELATIONSHIP_KEY, KIND_ASSERTION_ID}:
            from .relationship_observation_keys import observation_keys

            present.update(
                observation_keys(
                    self.session,
                    run_id=self.run_id,
                    generation=self.generation,
                    relationship_keys=kind == KIND_RELATIONSHIP_KEY,
                    keys=requested,
                )
            )
        return present

    def missing_entity_key_windows(self, keys: Iterable[str]) -> Iterator[list[str]]:
        """Missing entity keys in bounded input-order windows."""

        entity = TabularMaterializationRunEntity
        key_model = TabularMaterializationRunKey
        for chunk in _chunks(keys, WINDOW):
            entity_keys = set(
                self.session.execute(
                    select(col(entity.row_key))
                    .where(col(entity.run_id) == self.run_id)
                    .where(col(entity.generation) == self.generation)
                    .where(col(entity.row_key).in_(chunk))
                ).scalars()
            )
            failed_keys = set(
                self.session.execute(
                    select(col(key_model.key))
                    .where(col(key_model.run_id) == self.run_id)
                    .where(col(key_model.generation) == self.generation)
                    .where(col(key_model.kind) == KIND_ENTITY_KEY)
                    .where(col(key_model.key).in_(chunk))
                ).scalars()
            )
            present = entity_keys | failed_keys
            missing = [key for key in chunk if key not in present]
            if missing:
                yield missing

    def iter_keys(self, kind: str) -> Iterator[str]:
        """Stream one key set in deterministic keyset pages."""

        key_model = TabularMaterializationRunKey
        last_key: str | None = None
        while True:
            stmt = (
                select(col(key_model.key))
                .where(col(key_model.run_id) == self.run_id)
                .where(col(key_model.generation) == self.generation)
                .where(col(key_model.kind) == kind)
                .order_by(col(key_model.key))
                .limit(WINDOW)
            )
            if last_key is not None:
                stmt = stmt.where(col(key_model.key) > last_key)
            page = list(self.session.execute(stmt).scalars())
            if not page:
                return
            yield from page
            last_key = page[-1]

    def count_keys(self, kind: str, *, is_new: bool | None = None) -> int:
        key_model = TabularMaterializationRunKey
        if kind in {KIND_RELATIONSHIP_KEY, KIND_ASSERTION_ID}:
            from .relationship_observation_keys import count_relationship_keys

            return count_relationship_keys(
                self.session,
                run_id=self.run_id,
                generation=self.generation,
                kind=kind,
                is_new=is_new,
            )
        stmt = (
            select(func.count())
            .select_from(key_model)
            .where(col(key_model.run_id) == self.run_id)
            .where(col(key_model.generation) == self.generation)
            .where(col(key_model.kind) == kind)
        )
        if is_new is not None:
            stmt = stmt.where(col(key_model.is_new).is_(is_new))
        return int(self.session.execute(stmt).scalar_one())

    def count_entities(self, scope: EntityScope = "all", *, is_new: bool | None = None) -> int:
        stmt = (
            select(func.count())
            .select_from(TabularMaterializationRunEntity)
            .where(self._entity_scope(scope, is_new=is_new))
        )
        return int(self.session.execute(stmt).scalar_one())

    def _entity_scope(self, scope: EntityScope, *, is_new: bool | None):
        return durable_entity_scope(
            self.run_id,
            self.generation,
            scope,
            is_new=is_new,
            include_compiled_existing=True,
        )

    def next_entity_ordinal(self) -> int:
        value = self.session.execute(
            select(func.max(TabularMaterializationRunEntity.ordinal)).where(
                col(TabularMaterializationRunEntity.run_id) == self.run_id,
                col(TabularMaterializationRunEntity.generation) == self.generation,
            )
        ).scalar_one()
        return int(value) + 1 if value is not None else 0

    def next_deferred_ordinal(self) -> int:
        value = self.session.execute(
            select(func.max(TabularMaterializationRunDeferredEdge.ordinal)).where(
                col(TabularMaterializationRunDeferredEdge.run_id) == self.run_id,
                col(TabularMaterializationRunDeferredEdge.generation) == self.generation,
            )
        ).scalar_one()
        return int(value) + 1 if value is not None else 0

    def entity_id_windows(
        self,
        size: int,
        scope: EntityScope = "all",
        *,
        is_new: bool | None = None,
        distinct: bool = False,
        include_compiled_existing: bool = True,
    ) -> Iterator[list[uuid.UUID]]:
        """Entity ids in row-loop order, one bounded page per iteration."""

        return durable_entity_id_windows(
            self.session,
            self.run_id,
            self.generation,
            size,
            scope,
            is_new=is_new,
            distinct=distinct,
            include_compiled_existing=include_compiled_existing,
        )

    def iter_entity_ids(
        self,
        scope: EntityScope = "all",
        *,
        is_new: bool | None = None,
        distinct: bool = False,
    ) -> Iterator[uuid.UUID]:
        for page in self.entity_id_windows(WINDOW, scope, is_new=is_new, distinct=distinct):
            yield from page

    def deferred_edge_windows(self, size: int) -> Iterator[list[tuple[int, str, dict[str, Any]]]]:
        """``(mapping_ordinal, target_row_key, payload)`` pages in defer order."""

        deferred = TabularMaterializationRunDeferredEdge
        last_ordinal = -1
        while True:
            stmt = (
                select(
                    col(deferred.ordinal),
                    col(deferred.mapping_ordinal),
                    col(deferred.target_row_key),
                    col(deferred.payload),
                )
                .where(col(deferred.run_id) == self.run_id)
                .where(col(deferred.generation) == self.generation)
                .where(col(deferred.ordinal) > last_ordinal)
                .order_by(col(deferred.ordinal))
                .limit(size)
            )
            rows = self.session.execute(stmt).all()
            if not rows:
                return
            yield [(mapping_ordinal, key, payload) for _o, mapping_ordinal, key, payload in rows]
            last_ordinal = rows[-1][0]


__all__ = [
    "KEY_KINDS",
    "KIND_ASSERTION_ID",
    "KIND_ENTITY_KEY",
    "KIND_RELATIONSHIP_ID",
    "KIND_RELATIONSHIP_KEY",
    "KIND_STAMPED_EDGE",
    "KIND_TIME_SERIES_REF",
    "KIND_UNMATERIALIZED_ROW",
    "KIND_UNRESOLVED_TARGET",
    "WINDOW",
    "RunEntityRef",
    "RunScratch",
    "stamped_edge_key",
]
