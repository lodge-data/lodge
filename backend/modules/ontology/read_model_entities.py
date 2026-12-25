"""Revision-visible entity read helpers."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Collection, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.session_pins import get_pinned
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.entity_branch_scope import entity_branch_scope_sql
from backend.modules.ontology.entity_visibility import (
    entities_by_id,
    world_only_predicate_sql,
)
from backend.modules.ontology.entity_visibility_ids import active_entity_ids_for_project
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.property_filters import PROJECT_ENTITY_IDS_SQL, PropertyFilter
from backend.modules.ontology.read_model_components import (  # noqa: F401
    active_component_entity_ids,
)
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql
from backend.modules.permissions.data_access.rules import AccessOperation
from backend.modules.project_branches.copy_on_write import logical_resource_ids_for_branch


@dataclass(frozen=True)
class ActiveEntityAggregate:
    """Revision-visible totals contributed by merged member records."""

    merged_mentions: int
    merged_records: int


def apply_active_entity_aggregate(
    rendered: dict[str, Any],
    aggregate: ActiveEntityAggregate | None,
) -> dict[str, Any]:
    """Attach active-revision record and mention totals to a rendered entity."""

    rendered["merged_record_count"] = 1 + (aggregate.merged_records if aggregate else 0)
    if aggregate is not None:
        rendered["mention_count"] = int(rendered.get("mention_count") or 0) + (
            aggregate.merged_mentions
        )
    return rendered


def _revision_keys(
    session: Session, *, project_id: uuid.UUID, entity_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
    """Each requested id -> the ids revision memberships may name it by.

    On a branch, a copy-on-write working copy is read under its own id, but a
    revision's membership names the Main entity it stands for when the
    revision resolved into Main's row (and the working copy when it resolved
    into the copy; the merge remaps those to Main). Both keys are the same
    entity. Outside a branch every id is its own only key.
    """

    keys = {entity_id: frozenset({entity_id}) for entity_id in entity_ids}
    branch_id = current_project_branch_id()
    if branch_id is None or not keys:
        return keys
    main_ids = logical_resource_ids_for_branch(
        session,
        branch_id=branch_id,
        project_id=project_id,
        resource_kind="entity",
        resource_ids=set(keys),
    )
    for copy_id, main_id in main_ids.items():
        keys[copy_id] = frozenset({copy_id, main_id})
    return keys


def active_entity_aggregates(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, ActiveEntityAggregate]:
    """Return merged-member totals for canonical entities in one query.

    Graph revisions intentionally preserve source entity rows for rollback.
    Read surfaces therefore need to add effective member values to the raw
    canonical row instead of treating ``entities.mention_count`` as the
    resolved total. A branch's working copy reports the totals of every
    membership naming it or the Main entity it stands for (``_revision_keys``).
    """

    if not entity_ids:
        return {}
    active_revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    if active_revision_id is None:
        return {}
    keys = _revision_keys(session, project_id=project_id, entity_ids=entity_ids)
    rows = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte()}
            SELECT
                membership.canonical_entity_id,
                COALESCE(SUM(member.mention_count), 0)::bigint AS merged_mentions,
                COUNT(member.id)::bigint AS merged_records
            FROM effective_revision_memberships membership
            JOIN entities member ON member.id = membership.member_entity_id
            WHERE membership.canonical_entity_id = ANY(CAST(:entity_ids AS uuid[]))
            GROUP BY membership.canonical_entity_id
            """
        ),
        {"active_revision_id": active_revision_id, "entity_ids": list(set().union(*keys.values()))},
    ).all()
    by_key = {row.canonical_entity_id: row for row in rows}
    aggregates: dict[uuid.UUID, ActiveEntityAggregate] = {}
    for entity_id, entity_keys in keys.items():
        found = [by_key[key] for key in entity_keys if key in by_key]
        if found:
            aggregates[entity_id] = ActiveEntityAggregate(
                merged_mentions=sum(int(row.merged_mentions) for row in found),
                merged_records=sum(int(row.merged_records) for row in found),
            )
    return aggregates


def active_revision_member_ids(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_ids: Sequence[uuid.UUID],
) -> set[uuid.UUID]:
    """Return requested entity ids retired by the active graph revision.

    A branch's working copy of a retired entity is retired with it.
    """

    if not entity_ids:
        return set()
    active_revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    if active_revision_id is None:
        return set()
    keys = _revision_keys(session, project_id=project_id, entity_ids=entity_ids)
    retired = set(
        session.execute(
            text(
                f"""
                WITH RECURSIVE
                {effective_revision_membership_cte()}
                SELECT DISTINCT member_entity_id
                FROM effective_revision_memberships
                WHERE member_entity_id = ANY(CAST(:entity_ids AS uuid[]))
                """
            ),
            {
                "active_revision_id": active_revision_id,
                "entity_ids": list(set().union(*keys.values())),
            },
        ).scalars()
    )
    return {entity_id for entity_id, entity_keys in keys.items() if entity_keys & retired}


def active_entities_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str | None = None,
    source_document_id: uuid.UUID | None = None,
    search_query: str | None = None,
    property_filters: Sequence[PropertyFilter] | None = None,
    operation: AccessOperation = "read",
    limit: int = 100,
    offset: int = 0,
    world_only: bool = False,
) -> list[Entity]:
    return entities_by_id(
        session,
        active_entity_ids_for_project(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_type=entity_type,
            source_document_id=source_document_id,
            search_query=search_query,
            property_filters=property_filters,
            operation=operation,
            limit=limit,
            offset=offset,
            world_only=world_only,
        ),
    )


@dataclass(frozen=True)
class EntityTypeAggregate:
    """What a type facet says about a type: how many, and how fresh."""

    count: int
    #: The newest instant an entity of the type claims for itself --
    #: ``valid_from`` where the type's time binding fills it, otherwise when a
    #: sync last touched the row. ``None`` when the type has no entities.
    latest_at: datetime | None


def active_entity_counts_by_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    world_only: bool = False,
    operation: AccessOperation = "aggregate",
    entity_types: Collection[str] | None = None,
) -> dict[str, int]:
    """Count visible entities by type through the active graph revision.

    ``world_only`` drops non-world stratum types so the entity-browser type
    facet matches the world-only listing; off by default for internal callers.
    ``entity_types`` limits the count to those types; ``None`` counts every type.
    """

    return {
        name: aggregate.count
        for name, aggregate in active_entity_aggregates_by_type(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            world_only=world_only,
            operation=operation,
            entity_types=entity_types,
        ).items()
    }


def active_entity_aggregates_by_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    world_only: bool = False,
    operation: AccessOperation = "aggregate",
    entity_types: Collection[str] | None = None,
) -> dict[str, EntityTypeAggregate]:
    """Count and date visible entities by type through the active graph
    revision. The date is the newest claimed instant, which is what a
    dashboard needs to say "hazards · 8 days old" beside a layer: a feed
    that stopped is indistinguishable from a quiet world without it.

    Main counts its base rows and merged members' rows; a selected branch
    counts Main plus its own rows. Another branch's rows are never counted.
    Only records the caller can read (row-level security) and that
    ``operation`` admits are counted; an empty visible set counts nothing.
    ``entity_types`` limits the scan to those types; ``None`` reads every type
    and an empty collection counts nothing."""

    if entity_types is not None and not entity_types:
        return {}
    active_revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    params: dict[str, object] = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "active_revision_id": active_revision_id,
    }
    type_predicate = ""
    if entity_types is not None:
        params["count_entity_types"] = sorted(entity_types)
        type_predicate = "AND entity_row.entity_type = ANY(:count_entity_types)"
    operation_predicate, operation_params = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="entity_row.id",
        candidate_ids_sql=PROJECT_ENTITY_IDS_SQL,
        operation=operation,
        prefix="count_operation",
    )
    params.update(operation_params)
    strata_predicate = world_only_predicate_sql(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        world_only=world_only,
        params=params,
        requested_types=entity_types or (),
    )
    params["current_project_branch_id"] = current_project_branch_id()
    branch_scope = entity_branch_scope_sql(
        current_branch_selected=params["current_project_branch_id"] is not None,
        set_based_entity_scope=False,
        entity_ids_param="entity_ids",
    )
    with_clause = ""
    revision_join = ""
    revision_filter = ""
    if active_revision_id is not None:
        membership_cte = effective_revision_membership_cte(include_self_overrides=True)
        with_clause = f"WITH RECURSIVE {membership_cte}"
        revision_join = """
                LEFT JOIN effective_revision_memberships membership
                  ON membership.member_entity_id = entity_row.id"""
        revision_filter = "AND membership.member_entity_id IS NULL"
    # One aggregate per Main arm, so each reads its own range of
    # ``ix_entities_active_branch_type``; the arms are disjoint.
    parts = [
        (branch_predicate, f"AND {operation_predicate}")
        for branch_predicate in branch_scope.main_arms or (branch_scope.entity_predicate,)
    ]
    arms = "\n            UNION ALL\n".join(
        f"""
                SELECT entity_row.entity_type, count(*) AS entity_count,
                       max(coalesce(entity_row.valid_from, entity_row.updated_at)) AS latest_at
                FROM entities entity_row{revision_join}
                WHERE entity_row.project_id = :project_id
                  AND entity_row.archived_at IS NULL
                  {type_predicate}
                  AND {branch_predicate}
                  {revision_filter}
                  AND ((:tenant_id IS NULL AND entity_row.tenant_id IS NULL)
                       OR entity_row.tenant_id = :tenant_id)
                  {strata_predicate}
                  {governance}
                GROUP BY entity_row.entity_type"""
        for branch_predicate, governance in parts
    )
    rows = session.execute(
        text(
            f"""
            {with_clause}
            SELECT arm.entity_type, sum(arm.entity_count)::bigint, max(arm.latest_at)
            FROM ({arms}
            ) arm
            GROUP BY arm.entity_type
            """
        ),
        params,
    )
    return {
        str(entity_type): EntityTypeAggregate(count=int(count or 0), latest_at=_aware(latest))
        for entity_type, count, latest in rows
    }


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def project_tenant_id(session: Session, project_id: uuid.UUID) -> uuid.UUID | None:
    # The request's authorization already loaded (and pinned) the row.
    project = get_pinned(session, Project, project_id)
    return project.tenant_id if project is not None else None


__all__ = [
    "EntityTypeAggregate",
    "active_entities_for_project",
    "active_entity_aggregates_by_type",
    "active_entity_counts_by_type",
    "active_revision_member_ids",
    "project_tenant_id",
]
