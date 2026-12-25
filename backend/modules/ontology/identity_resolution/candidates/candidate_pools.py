"""The records each side of candidate generation draws from.

Every blocking lane pairs a *source* record with a *neighbour* record. Within a
project both come from one pool: the run's project, type scope, and selected
branch overlay. A cross-project pass pairs the source project's records with
another project's: the neighbour pool is the target project's Main, and both
sides are limited to the records the run's initiator may read.

The lanes build their SQL from these pools, so the within-project pass and the
cross-project pass run the same lane code. A within-project pool binds the
legacy names (``:project_id``, ``:type_scope_*``) and emits the same SQL the
lanes always ran. A cross-project source pool keeps those names and its
neighbour pool binds prefixed ones, so both share a statement.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import TextClause, text

from backend.core.ontology.branch_scope_sql import branch_overlay_predicate_sql
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.ontology.identity_resolution.candidates.embedding_scope_sql import (
    embedding_stored_type_predicate,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    TypeCandidateScope,
    type_scope_predicate,
)


@dataclass(frozen=True)
class CandidatePool:
    """One side's records: a project, a type scope, a visibility, and readability."""

    project_id: uuid.UUID
    scope: TypeCandidateScope
    #: Bind-name prefix; empty for the within-project pool.
    param_prefix: str = ""
    #: Read the owner's Main instead of the selected branch overlay.
    main_only: bool = False
    #: Records with no access tuple or one of these; ``None`` reads every record.
    readable_tuple_ids: frozenset[uuid.UUID] | None = None

    def bind(self, name: str) -> str:
        return f"{self.param_prefix}{name}"

    def entity_predicate(self, alias: str) -> str:
        """Unarchived, in-scope, visible, readable ``entities`` rows of this pool."""

        parts = [
            f"{alias}.project_id = :{self.bind('project_id')}",
            tenant_predicate_sql(alias),
            type_scope_predicate(alias, param_prefix=self.param_prefix, main_only=self.main_only),
            f"{alias}.archived_at IS NULL",
        ]
        if self.readable_tuple_ids is not None:
            parts.append(self._readable_sql(alias))
        return "\n              AND ".join(parts)

    def readable_clause(self, alias: str) -> TextClause | None:
        """The readability predicate as a bound clause, for ORM queries; ``None`` reads all."""

        if self.readable_tuple_ids is None:
            return None
        return text(self._readable_sql(alias)).bindparams(
            **{self.bind("readable_tuple_ids"): self._readable_param()}
        )

    def _readable_sql(self, alias: str) -> str:
        # access_tuple_id is a governed column the ORM model does not map.
        return (
            f"({alias}.access_tuple_id IS NULL OR {alias}.access_tuple_id "
            f"= ANY(CAST(:{self.bind('readable_tuple_ids')} AS uuid[])))"
        )

    def _readable_param(self) -> list[str]:
        return sorted(str(value) for value in self.readable_tuple_ids or ())

    def row_visibility_sql(self, alias: str, *, table: str) -> str:
        """Visibility of a project-scoped side table row (claims, embeddings)."""

        if self.main_only:
            return main_owned_sql(alias, table=table)
        return branch_overlay_predicate_sql(alias, table=table)

    def embedding_predicate(self, alias: str) -> str:
        """``entity_embeddings`` rows stored for this pool's project and scope."""

        stored_type = embedding_stored_type_predicate(alias, param_prefix=self.param_prefix)
        return (
            f"{alias}.project_id = :{self.bind('project_id')}"
            f"\n              AND {stored_type}"
            f"\n              AND {self.row_visibility_sql(alias, table='entity_embeddings')}"
        )

    def params(self) -> dict[str, object]:
        params: dict[str, object] = {
            self.bind("project_id"): self.project_id,
            **self.scope.sql_params(param_prefix=self.param_prefix),
        }
        if self.readable_tuple_ids is not None:
            params[self.bind("readable_tuple_ids")] = self._readable_param()
        return params


@dataclass(frozen=True)
class CrossProjectSides:
    """What turns a lane bipartite: the run's readable source pool and another project's pool."""

    source: CandidatePool
    neighbour: CandidatePool
    #: The neighbour project's active graph revision on its Main, read once per
    #: pass; ``None`` when that project has none.
    neighbour_revision_id: uuid.UUID | None = None


@dataclass(frozen=True)
class CandidatePools:
    """The source and neighbour pools of one pass; one shared tenant."""

    tenant_id: uuid.UUID | None
    source: CandidatePool
    neighbour: CandidatePool

    @classmethod
    def resolve(
        cls,
        *,
        tenant_id: uuid.UUID | None,
        project_id: uuid.UUID,
        scope: TypeCandidateScope,
        cross: CrossProjectSides | None = None,
    ) -> CandidatePools:
        """The run's own pool on both sides, or its readable records against ``cross``."""

        if cross is None:
            pool = CandidatePool(project_id=project_id, scope=scope)
            return cls(tenant_id=tenant_id, source=pool, neighbour=pool)
        if not cross.neighbour.param_prefix:
            raise ValueError("a cross-project neighbour pool needs its own bind prefix")
        if cross.source.project_id != project_id or cross.source.scope != scope:
            raise ValueError("a cross-project source pool is the run's project and type scope")
        return cls(tenant_id=tenant_id, source=cross.source, neighbour=cross.neighbour)

    @property
    def bipartite(self) -> bool:
        """Pairs join a source record to a neighbour from a different pool."""

        return self.source != self.neighbour

    @property
    def is_empty(self) -> bool:
        return self.source.scope.is_empty or self.neighbour.scope.is_empty

    def params(self) -> dict[str, object]:
        return {"tenant_id": self.tenant_id, **self.source.params(), **self.neighbour.params()}

    def block_members_sql(self, column: str, *, distinct: bool = False) -> str:
        """A SQL block's member columns: ``entity_ids`` and ``block_size``.

        In a bipartite pass ``entity_ids`` holds the block's source records and
        ``neighbour_ids`` its neighbour records (rows carry a ``side``: 0 source,
        1 neighbour); ``block_size`` counts both.
        """

        member = f"DISTINCT {column}" if distinct else column
        ordered = f"array_agg({member} ORDER BY {column})"
        count = self.block_count_sql(column, distinct=distinct)
        if not self.bipartite:
            return f"{ordered} AS entity_ids,\n                {count}::bigint AS block_size"
        return (
            f"{ordered} FILTER (WHERE side = 0) AS entity_ids,\n"
            f"                {ordered} FILTER (WHERE side = 1) AS neighbour_ids,\n"
            f"                {count}::bigint AS block_size"
        )

    def block_having_sql(self, column: str, *, distinct: bool = False) -> str:
        """A block worth expanding: two members, or a member on each side."""

        if self.bipartite:
            return "bool_or(side = 0) AND bool_or(side = 1)"
        return f"{self.block_count_sql(column, distinct=distinct)} > 1"

    @staticmethod
    def block_count_sql(column: str, *, distinct: bool = False) -> str:
        return f"count(DISTINCT {column})" if distinct else "count(*)"

    def side_column_sql(self, side: int) -> str:
        """The ``side`` select item of a pool's rows; empty outside a bipartite pass."""

        return f"{side} AS side," if self.bipartite else ""

    def block_pair_count_sql(self) -> str:
        """Pairs one block expands to."""

        if self.bipartite:
            return "(cardinality(entity_ids)::bigint * cardinality(neighbour_ids))"
        return "((block_size * (block_size - 1)) / 2)"

    def block_pairs_join_sql(self) -> str:
        """Unnest one block (``block``) into ``left_entity`` / ``right_entity`` pairs."""

        if self.bipartite:
            return """CROSS JOIN LATERAL unnest(block.entity_ids) AS left_entity(entity_id)
            CROSS JOIN LATERAL unnest(block.neighbour_ids) AS right_entity(entity_id)"""
        return """CROSS JOIN LATERAL unnest(block.entity_ids)
                WITH ORDINALITY AS left_entity(entity_id, left_ord)
            JOIN LATERAL unnest(block.entity_ids)
                WITH ORDINALITY AS right_entity(entity_id, right_ord)
              ON right_entity.right_ord > left_entity.left_ord"""

    def union_rows_sql(self, rows: Callable[[CandidatePool, int], str]) -> str:
        """``rows(pool, side)`` for the source pool, unioned with the neighbour's when bipartite."""

        if not self.bipartite:
            return rows(self.source, 0)
        return f"{rows(self.source, 0)}\n            UNION ALL\n{rows(self.neighbour, 1)}"


def concrete_type_scope(entity_type: str) -> TypeCandidateScope:
    """Exactly one type: a cross-project link type names both sides' types."""

    return TypeCandidateScope(
        all_world=False,
        comparable=(entity_type,),
        excluded_non_world=(),
        is_empty=False,
    )


def tenant_predicate_sql(alias: str) -> str:
    """``alias.tenant_id`` matches ``:tenant_id``, a null tenant included."""

    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


__all__ = [
    "CandidatePool",
    "CandidatePools",
    "CrossProjectSides",
    "concrete_type_scope",
    "tenant_predicate_sql",
]
