"""Current-graph constraints loaded for prospective identity components."""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import (
    branch_resource_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.models.knowledge.entity_resolution_decisions import human_decision_sql
from backend.modules.ontology.identity_resolution.decisions.branch_visibility import (
    settled_decision_branch_sql,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.specialization import SPECIALIZATION_RELATIONSHIP_TYPE


@dataclass(frozen=True)
class CannotLinkEdge:
    """One human cannot-link, its endpoints mapped to their current survivors.

    An endpoint a physical merge deleted keeps its id in ``pair_key`` but its
    column is NULL, so its id and survivor are NULL here; the caller decides
    how to follow it.
    """

    decision_id: uuid.UUID
    pair_key: str
    source_entity_id: uuid.UUID | None
    candidate_entity_id: uuid.UUID | None
    canonical_source_entity_id: uuid.UUID | None
    canonical_candidate_entity_id: uuid.UUID | None


def protected_cannot_link_edges(
    session: Session,
    *,
    revision_id: uuid.UUID | None,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type_name: str,
) -> list[CannotLinkEdge]:
    # People's decisions are few and the partial human-pair index covers them,
    # so read those first and resolve only their endpoints in the revision
    # instead of building the project's whole effective membership.
    decisions = session.execute(
        text(
            f"""
            SELECT decision.id, decision.pair_key,
                   decision.source_entity_id, decision.candidate_entity_id
            FROM entity_resolution_decisions decision
            WHERE decision.project_id = :project_id
              AND ((:tenant_id IS NULL AND decision.tenant_id IS NULL)
                   OR decision.tenant_id = :tenant_id)
              AND {settled_decision_branch_sql("decision")}
              AND decision.status = 'rejected'
              AND {human_decision_sql("decision")}
              AND (
                :entity_type_name = '*'
                OR decision.entity_type_name = :entity_type_name
                OR decision.entity_type_name = '*'
              )
            """
        ),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "entity_type_name": entity_type_name,
            **branch_scope_sql_params(),
        },
    ).all()
    endpoint_ids = {
        endpoint_id
        for row in decisions
        for endpoint_id in (row.source_entity_id, row.candidate_entity_id)
        if endpoint_id is not None
    }
    canonical = _revision_canonical_ids(session, revision_id=revision_id, entity_ids=endpoint_ids)
    return [
        CannotLinkEdge(
            decision_id=row.id,
            pair_key=row.pair_key,
            source_entity_id=row.source_entity_id,
            candidate_entity_id=row.candidate_entity_id,
            canonical_source_entity_id=canonical.get(row.source_entity_id, row.source_entity_id),
            canonical_candidate_entity_id=canonical.get(
                row.candidate_entity_id, row.candidate_entity_id
            ),
        )
        for row in decisions
    ]


def _revision_canonical_ids(
    session: Session, *, revision_id: uuid.UUID | None, entity_ids: set[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Member -> canonical for the given ids in the revision's effective membership."""

    if revision_id is None or not entity_ids:
        return {}
    membership = effective_revision_membership_cte(
        include_self_overrides=True,
        inline=True,
        output_member_entity_ids_param="entity_ids",
    )
    rows = session.execute(
        text(
            f"""WITH RECURSIVE {membership}
            SELECT member_entity_id, canonical_entity_id FROM effective_revision_memberships"""
        ),
        {"active_revision_id": revision_id, "entity_ids": sorted(entity_ids, key=str)},
    ).all()
    return {member: canonical for member, canonical in rows}


def protected_cannot_link_adjacency(
    session: Session,
    *,
    revision_id: uuid.UUID | None,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type_name: str,
) -> dict[uuid.UUID, set[uuid.UUID]]:
    adjacency: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for edge in protected_cannot_link_edges(
        session,
        revision_id=revision_id,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type_name=entity_type_name,
    ):
        left_id = edge.canonical_source_entity_id
        right_id = edge.canonical_candidate_entity_id
        if left_id is None or right_id is None or left_id == right_id:
            continue
        adjacency[left_id].add(right_id)
        adjacency[right_id].add(left_id)
    return adjacency


def component_properties_by_canonical(
    session: Session,
    *,
    revision_id: uuid.UUID | None,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    canonical_entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, tuple[dict[str, object], ...]]:
    if not canonical_entity_ids:
        return {}
    canonical_ids = [str(entity_id) for entity_id in sorted(canonical_entity_ids, key=str)]
    rows = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(include_self_overrides=True)},
            component_members AS (
                SELECT entity.id AS canonical_entity_id, entity.id AS member_entity_id
                FROM entities entity
                WHERE entity.id = ANY(CAST(:canonical_ids AS uuid[]))
                  AND {branch_resource_overlay_predicate_sql("entity", resource_kind="entity")}
                UNION
                SELECT membership.canonical_entity_id, membership.member_entity_id
                FROM effective_revision_memberships membership
                WHERE membership.canonical_entity_id = ANY(CAST(:canonical_ids AS uuid[]))
            )
            SELECT component.canonical_entity_id, entity.properties
            FROM component_members component
            JOIN entities entity ON entity.id = component.member_entity_id
            WHERE entity.project_id = :project_id
              AND ((:tenant_id IS NULL AND entity.tenant_id IS NULL)
                   OR entity.tenant_id = :tenant_id)
              AND {branch_resource_overlay_predicate_sql("entity", resource_kind="entity")}
            """
        ),
        {
            "active_revision_id": revision_id,
            "canonical_ids": canonical_ids,
            "project_id": project_id,
            "tenant_id": tenant_id,
            **branch_scope_sql_params(),
        },
    )
    properties: dict[uuid.UUID, list[dict[str, object]]] = defaultdict(list)
    for row in rows:
        properties[row.canonical_entity_id].append(dict(row.properties or {}))
    return {entity_id: tuple(values) for entity_id, values in properties.items()}


def canonical_relationship_adjacency(
    session: Session,
    *,
    revision_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    canonical_entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Accepted relationships between two of ``canonical_entity_ids``.

    Only an edge with both canonical endpoints among the merge candidates can
    collapse into a self-loop, so the read is bounded by the candidates rather
    than the project. Reading every relationship of a large project can hold
    gigabytes in the worker and OOM-kill it.
    """

    if not canonical_entity_ids:
        return {}
    canonical_ids = [str(entity_id) for entity_id in sorted(canonical_entity_ids, key=str)]
    rows = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(include_self_overrides=True)}
            SELECT
                COALESCE(from_membership.canonical_entity_id, relationship.from_entity_id)
                    AS canonical_from_entity_id,
                COALESCE(to_membership.canonical_entity_id, relationship.to_entity_id)
                    AS canonical_to_entity_id
            FROM entity_relationships relationship
            LEFT JOIN effective_revision_memberships from_membership
              ON from_membership.member_entity_id = relationship.from_entity_id
            LEFT JOIN effective_revision_memberships to_membership
              ON to_membership.member_entity_id = relationship.to_entity_id
            WHERE relationship.project_id = :project_id
              AND ((:tenant_id IS NULL AND relationship.tenant_id IS NULL)
                   OR relationship.tenant_id = :tenant_id)
              AND relationship.review_status = 'accepted'
              AND {
                branch_resource_overlay_predicate_sql(
                    "relationship",
                    resource_kind="relationship",
                )
            }
              AND relationship.relationship_type != :specialization_type
              AND COALESCE(from_membership.canonical_entity_id, relationship.from_entity_id)
                  = ANY(CAST(:canonical_ids AS uuid[]))
              AND COALESCE(to_membership.canonical_entity_id, relationship.to_entity_id)
                  = ANY(CAST(:canonical_ids AS uuid[]))
            """
        ),
        {
            "active_revision_id": revision_id,
            "canonical_ids": canonical_ids,
            "project_id": project_id,
            "tenant_id": tenant_id,
            "specialization_type": SPECIALIZATION_RELATIONSHIP_TYPE,
            **branch_scope_sql_params(),
        },
    )
    adjacency: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for row in rows:
        left_id = row.canonical_from_entity_id
        right_id = row.canonical_to_entity_id
        if left_id == right_id:
            continue
        adjacency[left_id].add(right_id)
        adjacency[right_id].add(left_id)
    return adjacency


__all__ = [
    "CannotLinkEdge",
    "canonical_relationship_adjacency",
    "component_properties_by_canonical",
    "protected_cannot_link_adjacency",
    "protected_cannot_link_edges",
]
