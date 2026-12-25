"""Which identifier namespaces a relationship may link a kind of record by."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access
from backend.api.tabular_ontology.models import IdentifierTargetNamespace
from backend.core.auth.base import AuthUser
from backend.modules.ontology.tabular_mapping.validation.identifier_relationships import (
    identifier_target_namespace_options,
)

router = APIRouter()


@router.get(
    "/projects/{project_id}/ontology/tabular/identifier-target-namespaces",
    response_model=list[IdentifierTargetNamespace],
)
def list_identifier_target_namespaces(
    project_id: uuid.UUID,
    entity_type: str = Query(min_length=1, max_length=256),
    user: AuthUser = Depends(get_current_user),
) -> list[IdentifierTargetNamespace]:
    """Namespaces declared unique for ``entity_type`` in this project, read on its Main.

    Gated like the mapping list: the names are schema vocabulary every member
    role reads. Saving a mapping applies the same rule, so an entry naming one
    of these passes the namespace checks.
    """

    with get_session() as session:
        project = verify_project_access(
            session, project_id, user, capability="ontology.schema.read"
        )
        return [
            IdentifierTargetNamespace(name=name, display_name=display_name)
            for name, display_name in identifier_target_namespace_options(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_type=entity_type.strip(),
            )
        ]
