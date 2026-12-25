"""Visible entity ids: the one place that decides which entities a caller sees.

Every entity listing (positional pages, keyset pages, batch lookups by id and
totals) runs through ``EntityVisibility`` so revision membership, branch
copy-on-write, operation requirements and world-only strata can never drift
between surfaces. Record and protected-value access is enforced by row-level
security on the caller's governed connection; this module adds the non-read
operation gate (and ``embed`` for public reads) before pagination.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Sequence

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.entities import Entity
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.entity_branch_scope import entity_branch_scope_sql
from backend.modules.ontology.entity_ordering import (
    CursorBoundary,
    EntityOrder,
    ordering_sql,
)
from backend.modules.ontology.entity_projection_visibility import (
    projection_visibility_rows,
)
from backend.modules.ontology.entity_revision_scope import revision_membership_sql
from backend.modules.ontology.entity_visibility_models import EntityPageRow
from backend.modules.ontology.entity_visibility_page import page_for_visibility
from backend.modules.ontology.entity_world_scope import world_only_predicate_sql
from backend.modules.ontology.identity_resolution.revisions.revision_effective_store import (
    effective_memberships_certified,
)
from backend.modules.ontology.property_filters import (
    PROJECT_ENTITY_IDS_SQL,
    PropertyFilter,
    property_filter_text_clauses,
)
from backend.modules.ontology.property_values.service import (
    property_definitions_for_project,
)
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql
from backend.modules.permissions.data_access.rules import AccessOperation

_SET_BASED_MEMBERSHIP_THRESHOLD = 512
_VISIBILITY_COLUMNS = (
    "id, project_id, tenant_id, project_branch_id, entity_type, canonical_name, "
    "mention_count, source_documents, created_at, updated_at, archived_at"
)


def entities_by_id(session: Session, ids: Sequence[uuid.UUID]) -> list[Entity]:
    """Load entity rows for already-visible ids, preserving the given order."""

    if not ids:
        return []
    rows = session.exec(select(Entity).where(col(Entity.id).in_(tuple(ids)))).all()
    by_id = {row.id: row for row in rows}
    return [by_id[entity_id] for entity_id in ids if entity_id in by_id]


@dataclass(frozen=True)
class EntityVisibility:
    """Predicates shared by pages, counts and batches, including branch and merge visibility."""

    session: Session
    with_clause: str
    from_clause: str
    where_clause: str
    params: dict[str, Any]
    operation: AccessOperation
    # On Main: the table itself (``from_clause`` is Main's rows as ``UNION
    # ALL`` arms) and each arm's predicate, so an ordered page reads every arm
    # as its own ordered, limited scan. Empty in a branch.
    table_from_clause: str = ""
    arm_predicates: tuple[str, ...] = ()
    # Relationship-filtered reads can restrict their WITH clause to one chunk.
    chunk_with_clause: str = ""
    # The bounded relationship-cohort size probe.
    cohort_probe_sql: str = ""
    # Selective filters disable a builtin order's broad first-name candidates.
    selective: bool = False
    properties_in_scope: bool = False

    def restricted_to(self, entity_ids: Sequence[uuid.UUID]) -> "EntityVisibility":
        """Restrict a relationship-filtered visibility without changing its guards."""

        if not self.chunk_with_clause:
            raise ValueError("Only a relationship-filtered visibility can be restricted")
        return replace(
            self,
            with_clause=self.chunk_with_clause,
            chunk_with_clause="",
            params={**self.params, "source_chunk_ids": list(entity_ids)},
        )

    def related_cohort_size(self, limit: int) -> int:
        """Count at most ``limit`` related entities to bound cohort-size probes."""

        if not self.cohort_probe_sql:
            raise ValueError("Only a relationship-filtered visibility has a related cohort")
        row = self.session.execute(
            text(self.cohort_probe_sql), {**self.params, "related_cohort_probe": limit}
        ).one()
        return int(row[0] or 0)

    def cursor_boundary(self, order: EntityOrder, cursor_entity_id: uuid.UUID) -> CursorBoundary:
        """Where ``cursor_entity_id`` sorts under this visibility's guards."""

        return self._boundary(order, cursor_entity_id)

    def page(
        self,
        *,
        order: EntityOrder,
        cursor_entity_id: uuid.UUID | None = None,
        cursor_boundary: CursorBoundary | None = None,
        limit: int,
        offset: int = 0,
        include_total: bool = False,
        projected_fields: Sequence[str] = (),
        compact: bool = False,
        ordered_candidates: bool = True,
        defer_protected_values: bool = False,
    ) -> list[EntityPageRow]:
        """Read an ordered page under this visibility's existing guards.

        Defer protected values only when the caller will rejoin them under the
        same principal before returning any projected properties.
        """
        page = page_for_visibility(
            self,
            order=order,
            cursor_entity_id=cursor_entity_id,
            cursor_boundary=cursor_boundary,
            limit=limit,
            offset=offset,
            include_total=include_total,
            projected_fields=projected_fields,
            compact=compact,
            ordered_candidates=ordered_candidates,
            defer_protected_values=defer_protected_values,
        )
        assert page is not None
        return page

    def projection_rows(self) -> list[EntityPageRow]:
        """Return identity rows under the same RLS, operation and branch guards.

        The caller restores its materialized cohort order; this read need not
        sort or count the directory again. Authorization is evaluated afresh.
        """

        return projection_visibility_rows(
            self.session,
            with_clause=self.with_clause,
            from_clause=self.from_clause,
            where_clause=self.where_clause,
            params=self.params,
        )

    def has_any(self) -> bool:
        """Probe the governed population without sorting or hydrating a page."""
        return bool(
            self.session.execute(
                text(
                    f"{self.with_clause} SELECT EXISTS (SELECT 1 "
                    f"{self.from_clause} {self.where_clause} LIMIT 1)"
                ),
                self.params,
            ).scalar_one()
        )

    def _boundary(self, order: EntityOrder, cursor_entity_id: uuid.UUID) -> CursorBoundary:
        ordering = ordering_sql(order, None, operation=self.operation)
        row = self.session.execute(
            text(f"""
                {self.with_clause}
                SELECT {ordering.sort_expression}
                {self.from_clause}
                {ordering.join}
                {self.where_clause}
                  AND entity_row.id = :cursor_entity_id
                """),
            {**self.params, **ordering.params, "cursor_entity_id": cursor_entity_id},
        ).first()
        if row is None:
            raise ValueError("Cursor is no longer valid; restart from the first page")
        return CursorBoundary(entity_id=cursor_entity_id, sort_value=row[0])

    def count(self) -> int:
        """How many entities the page query would visit in total."""

        return self.count_without_window()

    def counts_by_type(self) -> dict[str, int]:
        """Visible entity counts per type, over the same rows a page visits."""

        rows = self.session.execute(
            text(f"""{self.with_clause}
                SELECT entity_row.entity_type, count(*)::bigint
                {self.from_clause}
                {self.where_clause}
                GROUP BY entity_row.entity_type"""),
            self.params,
        ).all()
        return {str(row[0]): int(row[1]) for row in rows}

    def count_without_window(self) -> int:
        """Count the same governed rows without slowing a page with a window aggregate."""

        row = self.session.execute(
            text(f"""
                {self.with_clause}
                SELECT count(*)::bigint
                {self.from_clause}
                {self.where_clause}
                """),
            self.params,
        ).one()
        return int(row[0] or 0)


def entity_visibility(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str | None = None,
    entity_types: Sequence[str] | None = None,
    entity_ids: Sequence[uuid.UUID] | None = None,
    source_document_id: uuid.UUID | None = None,
    property_filters: Sequence[PropertyFilter] | None = None,
    definitions_by_name: Mapping[str, Any] | None = None,
    correlated_property_filters: bool = False,
    bounded_directory: bool = False,
    ordered_candidate_scope: bool = False,
    bounded_cursor_scope: bool = False,
    include_projected_properties: bool = False,
    operation: AccessOperation = "read",
    search_query: str | None = None,
    world_only: bool = False,
    _cte_prefix: str = "",
) -> EntityVisibility:
    if _cte_prefix not in {"", "related_"}:
        raise ValueError("Unsupported entity visibility CTE namespace")
    active_revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    params: dict[str, Any] = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        # "" is no filter, not a type no row carries.
        "entity_type": entity_type or None,
        "source_document_id": (str(source_document_id) if source_document_id is not None else None),
        "active_revision_id": active_revision_id,
        # Main binds NULL; a branch additionally sees its own rows.
        "current_project_branch_id": current_project_branch_id(),
        "search_query": (
            f"%{search_query.strip()}%" if search_query and search_query.strip() else None
        ),
    }
    if ordered_candidate_scope and entity_ids is not None:
        raise ValueError("Ordered candidates cannot be combined with explicit entity IDs")
    if bounded_cursor_scope and (entity_ids is None or len(entity_ids) != 1):
        raise ValueError("A bounded cursor scope requires exactly one entity ID")
    set_based_entity_scope = entity_ids is not None and (
        bounded_cursor_scope or len(entity_ids) > _SET_BASED_MEMBERSHIP_THRESHOLD
    )
    scoped_entities = set_based_entity_scope or ordered_candidate_scope
    entity_table = f"{_cte_prefix}scoped_entities" if scoped_entities else "entities"
    branch_scope = entity_branch_scope_sql(
        current_branch_selected=current_project_branch_id() is not None,
        set_based_entity_scope=set_based_entity_scope,
        entity_ids_param="entity_ids",
        cte_prefix=_cte_prefix,
    )
    predicates: list[str] = [
        "entity_row.project_id = :project_id",
        "entity_row.archived_at IS NULL",
        "((:tenant_id IS NULL AND entity_row.tenant_id IS NULL)"
        " OR entity_row.tenant_id = :tenant_id)",
        "(:entity_type IS NULL OR entity_row.entity_type = :entity_type)",
        # Copy-on-write suppression belongs in the id query, before LIMIT.
        branch_scope.entity_predicate,
        "(:search_query IS NULL OR entity_row.canonical_name ILIKE :search_query)",
        # ``source_documents`` is a text array of contributing document ids.
        "(:source_document_id IS NULL OR :source_document_id = ANY(entity_row.source_documents))",
    ]
    if entity_types:
        params["entity_types"] = sorted(entity_types)
        predicates.append("entity_row.entity_type = ANY(CAST(:entity_types AS text[]))")
    if entity_ids is not None:
        params["entity_ids"] = list(entity_ids)
        predicates.append("entity_row.id = ANY(CAST(:entity_ids AS uuid[]))")
    property_scope_cte = ""
    if property_filters:
        set_based_property_scope = (
            correlated_property_filters and set_based_entity_scope and not bounded_directory
        )
        fragments, filter_params = property_filter_text_clauses(
            property_filters,
            definitions_by_name=(
                definitions_by_name
                if definitions_by_name is not None
                else property_definitions_for_project(
                    session, tenant_id=tenant_id, project_id=project_id
                )
            ),
            operation=operation,
            entity_alias=("property_scope_entity" if set_based_property_scope else "entity_row"),
            preserve_entity_scope=correlated_property_filters and not set_based_property_scope,
            set_based_entity_ids_param=("entity_ids" if set_based_property_scope else None),
            operation_entity_cte=entity_table if scoped_entities else None,
        )
        params.update(filter_params)
        if set_based_property_scope:
            property_scope_name = f"{_cte_prefix}property_filtered_entities"
            property_scope_cte = f"""{property_scope_name} AS MATERIALIZED (
                SELECT property_scope_entity.id AS entity_id
                FROM entities property_scope_entity
                WHERE property_scope_entity.id = ANY(CAST(:entity_ids AS uuid[]))
                  AND property_scope_entity.project_id = :project_id
                  AND ((:tenant_id IS NULL AND property_scope_entity.tenant_id IS NULL)
                       OR property_scope_entity.tenant_id = :tenant_id)
                  AND {" AND ".join(fragments)}
            )"""
            predicates.append(f"entity_row.id IN (SELECT entity_id FROM {property_scope_name})")
        else:
            predicates.extend(fragments)
    if scoped_entities:
        operation_candidates = (
            f"SELECT operation_candidate.id FROM {entity_table} operation_candidate "
            "WHERE operation_candidate.project_id = :project_id"
        )
    else:
        operation_candidates = PROJECT_ENTITY_IDS_SQL
        if entity_ids is not None:
            operation_candidates += " AND operation_candidate.id = ANY(CAST(:entity_ids AS uuid[]))"
    operation_guard, operation_params = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="entity_row.id",
        candidate_ids_sql=operation_candidates,
        operation=operation,
        prefix=f"{_cte_prefix}entity_operation",
    )
    if operation_params:
        params.update(operation_params)
        predicates.append(operation_guard)
    # This helper returns a fragment that already starts with ``AND``.
    trailing = world_only_predicate_sql(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        world_only=world_only,
        params=params,
        requested_types=[*([entity_type] if entity_type else []), *(entity_types or [])],
    )
    with_clauses: list[str] = list(branch_scope.ctes)
    properties_in_scope = False
    if scoped_entities:
        # Owner arms reuse this request's governed cohort and RLS evaluation.
        columns = _VISIBILITY_COLUMNS
        if include_projected_properties:
            columns += ", properties"
            properties_in_scope = True
        if ordered_candidate_scope:
            with_clauses.append(f"""{entity_table} AS MATERIALIZED (
                SELECT found.* FROM ordered_entity_candidates candidate
                JOIN LATERAL (
                    SELECT {columns} FROM entities WHERE id = candidate.id OFFSET 0
                ) found ON TRUE
            )""")
        else:
            with_clauses.append(f"""{entity_table} AS MATERIALIZED (
                SELECT {columns} FROM entities
                WHERE id = ANY(CAST(:entity_ids AS uuid[]))
            )""")
    source = f"{entity_table} entity_row"
    table_from_clause = ""
    arm_predicates: tuple[str, ...] = ()
    if branch_scope.main_arms:
        table_from_clause = f"FROM {source}" + branch_scope.entity_joins
        arm_predicates = branch_scope.main_arms
        # Main's disjoint owner arms retain each owner's index; a shared OR
        # instead scans every branch. The member arm runs only with members.
        source = (
            "("
            + " UNION ALL ".join(
                f"SELECT * FROM {entity_table} entity_row WHERE {arm}" for arm in arm_predicates
            )
            + ") entity_row"
        )
        predicates.remove(branch_scope.entity_predicate)
    from_clause = f"FROM {source}" + branch_scope.entity_joins
    revision_filter = ""
    if active_revision_id is not None:
        # Bounded typed directories can make a nested anti-join repeatedly scan
        # the materialized set. The certified point path uses the membership
        # index and rechecks the certificate in the page statement itself.
        use_set_membership = set_based_entity_scope
        if bounded_directory and set_based_entity_scope:
            use_set_membership = not effective_memberships_certified(
                session, revision_id=active_revision_id
            )
        membership_cte, membership_join, revision_filter = revision_membership_sql(
            set_based=use_set_membership, cte_prefix=_cte_prefix
        )
        with_clauses.append(membership_cte)
        from_clause += membership_join
        if table_from_clause:
            table_from_clause += membership_join
    if property_scope_cte:
        with_clauses.append(property_scope_cte)
    with_clause = ""
    if with_clauses:
        with_clause = (
            "WITH RECURSIVE\n" if active_revision_id is not None else "WITH\n"
        ) + ",\n".join(with_clauses)
    return EntityVisibility(
        session=session,
        with_clause=with_clause,
        from_clause=from_clause,
        where_clause="WHERE " + "\n  AND ".join(predicates) + "\n" + trailing + revision_filter,
        params=params,
        operation=operation,
        table_from_clause=table_from_clause,
        arm_predicates=arm_predicates,
        properties_in_scope=properties_in_scope,
        selective=bool(
            property_filters
            or entity_ids is not None
            or entity_types
            or source_document_id is not None
            or params["search_query"] is not None
        ),
    )


__all__ = [
    "EntityPageRow",
    "EntityVisibility",
    "entities_by_id",
    "entity_visibility",
    "world_only_predicate_sql",
]
