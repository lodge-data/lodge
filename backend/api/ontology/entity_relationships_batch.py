"""Batch relationship reads for many entities at once.

Each requested id resolves through the identity resolver, as in
``/entities/batch``: merged ids answer with their survivor and deleted ids with
their tombstone in ``refs``. The visible subset is then answered from one query.
Hidden entities are omitted from ``items`` and reported ``not_found`` in ``refs``.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query, Request

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_batch_models import RelationshipBatchRequest
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    record_entity_content_disclosure,
)
from backend.api.ontology.entity_ref_reads import batch_ref_entries
from backend.api.ontology.entity_relationships import validate_relationship_time_window
from backend.api.ontology.entity_schemas import EntityRelationshipsBatch
from backend.api.response_docs import documented
from backend.core.auth.base import AuthUser
from backend.modules.ontology.read_model_entities import project_tenant_id
from backend.modules.ontology.read_models.entity_windows import (
    RelationshipReadModelWindow,
    relationship_read_model_windows_for_entities,
)

router = APIRouter()


@router.post("/entities/relationships/batch", response_model=documented(EntityRelationshipsBatch))
def batch_entity_relationships(
    request: Request,
    body: RelationshipBatchRequest,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """The first relationship window of up to 200 entities in one request.

    Each entity's window is the same bounded, temporal, canonical view the
    single-entity route returns, computed for the whole batch in one query.
    ``view=summary`` omits properties and evidence hydration; each returned
    relationship id can still be opened through the full relationship route.
    """

    validate_relationship_time_window(
        valid_at=body.valid_at, valid_from=body.valid_from, valid_to=body.valid_to
    )

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        tenant_id = project_tenant_id(session, project_id)
        # Each requested id resolves first: a merged id answers with its survivor,
        # a deleted id with its tombstone, and an unreadable one as not found.
        refs, resolved_ids = batch_ref_entries(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_ids=body.entity_ids,
            include_all=True,
        )
        windows = relationship_read_model_windows_for_entities(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_ids=resolved_ids,
            limit_per_entity=body.limit_per_entity,
            as_of=body.valid_at,
            valid_from=body.valid_from,
            valid_to=body.valid_to,
            relationship_type=body.relationship_type,
            view=body.view,
        )
        empty = RelationshipReadModelWindow(
            rows=[], limit=body.limit_per_entity, has_more=False, total=0
        )
        items = []
        for entity_id in resolved_ids:
            window = windows.get(entity_id, empty)
            items.append(
                {
                    "entity_id": str(entity_id),
                    "relationships": window.rows,
                    "relationships_window": window.meta(),
                }
            )
        record_entity_content_disclosure(
            session,
            request,
            project_id,
            user,
            asset_type="ontology_relationships",
            asset_id=project_id,
            details={
                "entity_count": len(items),
                "relationship_count": sum(len(window.rows) for window in windows.values()),
            },
        )
        return {
            "valid_at": body.valid_at,
            "valid_from": body.valid_from,
            "valid_to": body.valid_to,
            "items": items,
            "refs": refs,
        }


__all__ = ["router"]
