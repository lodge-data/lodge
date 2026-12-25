"""Admin endpoint for ontology-aware autocomplete.

Single GET route that the transform editor calls on each
keystroke to populate its autocomplete dropdown:

  GET /admin/ontology/autocomplete?kind=...&q=...&entity_type=...&limit=...

The query string was chosen over a POST body so the editor can
hit it via plain ``fetch`` with no JSON parsing cost. It needs
the ``ontology.schema.read`` capability, which every project
member holds: the route lives under the admin prefix because the
transform editor does, not because the read is privileged. It has
never actually been admin-only.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.ontology import (
    AUTOCOMPLETE_KINDS,
    MissingEntityTypeError,
    Suggestion,
    TypeNotFoundError,
    UnknownKindError,
    suggest,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin/ontology/autocomplete",
    tags=["admin", "ontology"],
)


# Pydantic shape for one suggestion row on the wire. ``extra``
# is intentionally a free-form dict — the transform editor
# reads kind-specific keys out of it (property: ``type``,
# ``required``, ``enum_values``; relationship_type: ``from_entity_type``
# etc.). Locking it to a closed schema would force an update
# every time the editor wanted a new hint field.
class SuggestionRead(BaseModel):
    name: str
    display_name: str
    description: Optional[str]
    deprecated: bool
    extra: dict


class AutocompleteResponse(BaseModel):
    suggestions: list[SuggestionRead]


def _to_read(suggestion: Suggestion) -> SuggestionRead:
    return SuggestionRead(
        name=suggestion.name,
        display_name=suggestion.display_name,
        description=suggestion.description,
        deprecated=suggestion.deprecated,
        extra=suggestion.extra,
    )


@router.get("", response_model=AutocompleteResponse)
def autocomplete(
    kind: str = Query(
        description=f"One of {sorted(AUTOCOMPLETE_KINDS)!r}.",
    ),
    q: Optional[str] = Query(default=None, max_length=128),
    entity_type: Optional[str] = Query(default=None, max_length=64),
    project_id: uuid.UUID = Query(),
    limit: int = Query(default=20, ge=1, le=200),
    user: AuthUser = Depends(get_current_user),
) -> AutocompleteResponse:
    """Return autocomplete suggestions ranked for the editor.

    422 on unknown kind or missing-entity_type-when-kind=property.
    404 when ``kind=property`` references an entity type that
    doesn't exist in the caller's tenant (anti-enumeration: same
    response shape as the rest of the admin ontology surface)."""
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(
            session, project_id, user, required_capability="ontology.schema.read"
        )
        project = verify_project_access(session, project_id, user)
        try:
            suggestions = suggest(
                session,
                tenant_id=project.tenant_id or tenant_id,
                project_id=project.id,
                kind=kind,
                q=q,
                entity_type=entity_type,
                limit=limit,
            )
        except UnknownKindError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except MissingEntityTypeError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except TypeNotFoundError as exc:
            # Static detail — do NOT echo the caller-supplied
            # entity_type back. Both missing and cross-tenant
            # produce the same 404; the dynamic message would
            # confirm to a probing caller exactly which name
            # was queried, helping a dictionary attack on
            # type-name space.
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="entity type not found",
            ) from exc
        return AutocompleteResponse(
            suggestions=[_to_read(s) for s in suggestions],
        )


__all__ = ["router"]
