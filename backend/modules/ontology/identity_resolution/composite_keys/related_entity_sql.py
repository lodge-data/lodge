"""The record each entity links to, as a value a composite key can compare."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.read_models.relationship_type_filter import RelationshipTypeFilter
from backend.modules.ontology.read_models.revision_entity_lookup import (
    active_entity_graph_revision_id_for_project,
)
from backend.modules.ontology.read_models.revision_relationship_candidates import (
    canonical_relationship_ctes_sql,
    relationship_operation_params,
)


def related_entity_join_sql(alias: str, *, relationship_type_param: str) -> str:
    """Join ``alias(entity_id, related_entity_id)``: the one record ``e`` links to now.

    Links are read through the canonical read model, so a link that names a
    merged record counts as one to the record it was merged into, and links
    stored as rows and as bundles count alike. An entity linked to no record,
    or to several different ones, has no row and is left out of the key: which
    of several records it shares with another entity is not evidence that the
    two are the same.
    """

    relationships = canonical_relationship_ctes_sql(
        per_requested_entity=False,
        types=RelationshipTypeFilter(any_of=False, bind=relationship_type_param),
    )
    return f"""
        JOIN (
            WITH RECURSIVE
            {effective_revision_membership_cte(include_self_overrides=True, inline=True)},
            {relationships}
            SELECT canonical_from_entity_id AS entity_id,
                   min(canonical_to_entity_id::text) AS related_entity_id
            FROM eligible_relationships
            GROUP BY canonical_from_entity_id
            HAVING count(DISTINCT canonical_to_entity_id) = 1
        ) {alias} ON {alias}.entity_id = e.id
    """


def related_entity_params(session: Session, *, project_id: uuid.UUID) -> dict[str, Any]:
    """The binds of ``related_entity_join_sql`` besides project, tenant and type."""

    return {
        "active_revision_id": active_entity_graph_revision_id_for_project(
            session, project_id=project_id
        ),
        "current_project_branch_id": current_project_branch_id(),
        "valid_at": utcnow(),
        "valid_from": None,
        "valid_to": None,
        **relationship_operation_params("read"),
    }


__all__ = ["related_entity_join_sql", "related_entity_params"]
