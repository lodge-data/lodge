"""One object's lifecycle: where it is, what is watching it, how it got here.

The operational surfaces are organized per mechanism -- a rules list, a runs
list, a state column -- which is how a builder thinks. The question an
operator actually asks is per object: "why is this prospect stuck?" Answering
it meant opening four screens and joining them by eye.

This is the join, as one read. It needs only ontology.data.read, because it
only reads.
"""

from __future__ import annotations

import uuid
from contextlib import ExitStack

from fastapi import APIRouter, Depends, Query

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.ontology.entity_read_policy import enforce_entity_content_read
from backend.api.ontology.entity_ref_reads import read_entity_ref
from backend.core.auth.base import AuthUser
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations.lifecycle_view import (
    DEFAULT_HISTORY_LIMIT,
    build_object_lifecycle,
)

router = APIRouter()

#: A history page an operator scans, not an export.
_MAX_HISTORY = 200


@router.get("/entities/{entity_id}/lifecycle")
def entity_lifecycle(
    entity_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(default=None),
    history_limit: int = Query(default=DEFAULT_HISTORY_LIMIT, ge=1, le=_MAX_HISTORY),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Current state, watching rules, transition history, and open runs."""
    with ExitStack() as stack, get_session() as session:
        entity, _redirected = read_entity_ref(
            session, stack, entity_id=entity_id, project_id=project_id, user=user
        )
        enforce_entity_content_read(
            session,
            entity.project_id,
            user,
            asset_kind=AssetKind.ENTITY.value,
            asset_id=entity.id,
        )
        # The entity was read on the caller's governed session: row-level
        # security already answered a record they may not read as missing.
        return build_object_lifecycle(session, entity=entity, history_limit=history_limit)


__all__ = ["router"]
