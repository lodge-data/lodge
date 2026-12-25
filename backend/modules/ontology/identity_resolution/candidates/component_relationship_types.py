"""Relationship endpoint constraints for prospective identity components."""

from __future__ import annotations

import uuid
from collections import defaultdict

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.ontology.identity_resolution.revisions.revision_components import (
    _canonical_entity_id,
    _EntityCanonicalRank,
)
from backend.modules.ontology.identity_resolution.revisions.revision_decision_ranks import (
    _entity_canonical_ranks,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


def canonical_ranks_for_components(
    session: Session,
    *,
    revision: EntityGraphRevision,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, _EntityCanonicalRank]:
    """Load the same ranks used by graph-revision canonical selection."""

    return _entity_canonical_ranks(
        session,
        revision=revision,
        entity_ids=sorted(entity_ids, key=str),
    )


def canonical_relationship_endpoint_types(
    session: Session,
    *,
    revision_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    canonical_entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, frozenset[str]]:
    """Return non-wildcard endpoint types required by accepted relationships."""

    if not canonical_entity_ids:
        return {}
    rows = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(include_self_overrides=True)},
            canonical_relationship_roles AS (
                SELECT
                    COALESCE(from_membership.canonical_entity_id,
                             relationship.from_entity_id) AS canonical_from_entity_id,
                    COALESCE(to_membership.canonical_entity_id,
                             relationship.to_entity_id) AS canonical_to_entity_id,
                    definition.from_entity_type,
                    definition.to_entity_type
                FROM entity_relationships relationship
                LEFT JOIN effective_revision_memberships from_membership
                  ON from_membership.member_entity_id = relationship.from_entity_id
                LEFT JOIN effective_revision_memberships to_membership
                  ON to_membership.member_entity_id = relationship.to_entity_id
                JOIN relationship_type_definitions definition
                  ON definition.project_id = relationship.project_id
                 AND definition.name = relationship.relationship_type
                 AND ((definition.tenant_id IS NULL AND relationship.tenant_id IS NULL)
                      OR definition.tenant_id = relationship.tenant_id)
                 AND definition.deprecated_at IS NULL
                WHERE relationship.project_id = :project_id
                  AND ((:tenant_id IS NULL AND relationship.tenant_id IS NULL)
                       OR relationship.tenant_id = :tenant_id)
                  AND relationship.review_status = 'accepted'
                  AND {main_owned_sql("relationship", table="entity_relationships")}
            ),
            endpoint_requirements AS (
                SELECT canonical_from_entity_id AS entity_id,
                       from_entity_type AS required_type
                FROM canonical_relationship_roles
                WHERE from_entity_type != '*'
                UNION ALL
                SELECT canonical_to_entity_id AS entity_id,
                       to_entity_type AS required_type
                FROM canonical_relationship_roles
                WHERE to_entity_type != '*'
            )
            SELECT entity_id, required_type
            FROM endpoint_requirements
            WHERE entity_id = ANY(CAST(:canonical_entity_ids AS uuid[]))
            """
        ),
        {
            "active_revision_id": revision_id,
            "project_id": project_id,
            "tenant_id": tenant_id,
            "canonical_entity_ids": [
                str(entity_id) for entity_id in sorted(canonical_entity_ids, key=str)
            ],
        },
    )
    required_by_entity: dict[uuid.UUID, set[str]] = defaultdict(set)
    for row in rows:
        required_by_entity[row.entity_id].add(str(row.required_type))
    return {
        entity_id: frozenset(required_types)
        for entity_id, required_types in required_by_entity.items()
    }


def prospective_endpoint_type_mismatches(
    *,
    component_entity_ids: set[uuid.UUID],
    ranks_by_entity_id: dict[uuid.UUID, _EntityCanonicalRank],
    required_types_by_entity_id: dict[uuid.UUID, frozenset[str]],
) -> tuple[str, tuple[str, ...]] | None:
    """Describe typed relationship roles the prospective canonical would violate."""

    required_types = {
        required_type
        for entity_id in component_entity_ids
        for required_type in required_types_by_entity_id.get(entity_id, ())
    }
    if not required_types:
        return None
    canonical_id = _canonical_entity_id(
        sorted(component_entity_ids, key=str),
        ranks_by_entity_id=ranks_by_entity_id,
    )
    canonical_rank = ranks_by_entity_id.get(canonical_id)
    canonical_type = canonical_rank.entity_type if canonical_rank is not None else ""
    mismatches = tuple(
        sorted(required_type for required_type in required_types if required_type != canonical_type)
    )
    if not mismatches:
        return None
    return canonical_type, mismatches


__all__ = [
    "canonical_ranks_for_components",
    "canonical_relationship_endpoint_types",
    "prospective_endpoint_type_mismatches",
]
