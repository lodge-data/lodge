"""Resolve cohort source entities to their current canonical owners."""

from __future__ import annotations

import uuid
from typing import Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id


def canonical_owners(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    source_entity_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, uuid.UUID]:
    ids = list(dict.fromkeys(source_entity_ids))
    if not ids:
        return {}
    revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    owners: dict[uuid.UUID, uuid.UUID] = {
        uuid.UUID(str(member_id)): uuid.UUID(str(canonical_id))
        for member_id, canonical_id in session.execute(
            text(
                """
                SELECT member_entity_id, canonical_entity_id
                FROM entity_graph_effective_memberships
                WHERE revision_id = :revision_id
                  AND member_entity_id = ANY(CAST(:entity_ids AS uuid[]))
                """
            ),
            {"revision_id": revision_id, "entity_ids": ids},
        ).all()
    }
    branch_id = current_project_branch_id()
    if branch_id is not None:
        canonical_ids = list({owners.get(entity_id, entity_id) for entity_id in ids})
        copies: dict[uuid.UUID, uuid.UUID] = {
            uuid.UUID(str(logical_id)): uuid.UUID(str(resource_id))
            for logical_id, resource_id in session.execute(
                text(
                    """
                    SELECT logical_resource_id, resource_id
                    FROM project_branch_changes
                    WHERE branch_id = :branch_id
                      AND project_id = :project_id
                      AND tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS uuid)
                      AND resource_kind = 'entity'
                      AND logical_resource_id = ANY(CAST(:canonical_ids AS uuid[]))
                    """
                ),
                {
                    "branch_id": branch_id,
                    "project_id": project_id,
                    "tenant_id": tenant_id,
                    "canonical_ids": canonical_ids,
                },
            ).all()
        }
        owners = {
            entity_id: copies.get(owner_id, owner_id) for entity_id, owner_id in owners.items()
        }
        for entity_id in ids:
            owners.setdefault(entity_id, copies.get(entity_id, entity_id))
    return owners
