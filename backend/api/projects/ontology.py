"""Project-facing endpoints for the ontology project-extension surface.

Endpoints:
  - ``GET /projects/{pid}/ontology/effective`` — resolved project view
    (registry types + legacy local JSONB types, with source badge)

Distinct from ``backend/api/ontology/__init__.py`` which handles the
existing per-project JSONB schema CRUD. This module preserves
compatibility with that older schema. Types of other projects are read
through ``GET /ontology/catalog``, never referenced.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.modules.ontology import effective_ontology
from backend.modules.ontology.source_writeback.verdict import project_edit_locks

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/projects/{project_id}/ontology", tags=["ontology"])


class ResolvedTypeRead(BaseModel):
    name: str
    display_name: str
    source: str
    # Named ``library_id`` for response compatibility; the value is the
    # type's registry row id.
    library_id: Optional[uuid.UUID]
    deprecated: bool
    properties: list[dict[str, Any]]
    extras: dict[str, Any]
    icon: Optional[str] = None
    color: Optional[str] = None


class EffectiveOntologyRead(BaseModel):
    project_id: uuid.UUID
    entity_types: list[ResolvedTypeRead]
    relationship_types: list[ResolvedTypeRead]


def _load_project(session, project_id: uuid.UUID, user: AuthUser) -> Project:
    """Verify access + return the project. ``verify_project_access``
    raises 404 on missing or unauthorized + returns the loaded
    Project on success — single round-trip, no redundant fetch."""
    return verify_project_access(session, project_id, user, capability="ontology.schema.read")


def _verify_project_ontology_read(session, project_id: uuid.UUID, user: AuthUser) -> None:
    verify_project_export_controls(
        session,
        project_id,
        user=user,
        operation=ProjectPolicyOperation.ASSET_READ_METADATA,
    )


def _with_locks(
    entity_type: str, properties: list[dict[str, Any]], locks: dict[tuple[str, str], str]
) -> list[dict[str, Any]]:
    """Each property, with ``read_only_reason`` when its source cannot take an edit now."""
    return [
        {**prop, "read_only_reason": locks[(entity_type, str(prop.get("name")))]}
        if isinstance(prop, dict) and (entity_type, str(prop.get("name"))) in locks
        else prop
        for prop in properties
    ]


@router.get("/effective", response_model=EffectiveOntologyRead)
def get_effective(
    project_id: uuid.UUID,
    with_edit_locks: bool = Query(
        False,
        description=(
            "Add read_only_reason to each entity property that Lodge cannot edit now "
            "because its source can never take the edit (a computed column, a record of a "
            "past event) or a setting must be reviewed first. Forms show those properties "
            "read-only with the reason. An edit waiting only on an edit permission, a "
            "reconnect or a column to pick is saved and queued, so it is not locked."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> EffectiveOntologyRead:
    with get_session() as session:
        project = _load_project(session, project_id, user)
        _verify_project_ontology_read(session, project_id, user)
        view = effective_ontology(session, project=project)
        locks = project_edit_locks(session, project) if with_edit_locks else {}
        return EffectiveOntologyRead(
            project_id=view.project_id,
            entity_types=[
                ResolvedTypeRead(
                    name=r.name,
                    display_name=r.display_name,
                    source=r.source,
                    library_id=r.registry_id,
                    deprecated=r.deprecated,
                    properties=_with_locks(r.name, list(r.properties or []), locks),
                    extras=r.extras,
                    icon=r.icon,
                    color=r.color,
                )
                for r in view.entity_types
            ],
            relationship_types=[
                ResolvedTypeRead(
                    name=r.name,
                    display_name=r.display_name,
                    source=r.source,
                    library_id=r.registry_id,
                    deprecated=r.deprecated,
                    properties=r.properties,
                    extras=r.extras,
                )
                for r in view.relationship_types
            ],
        )
