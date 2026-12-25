"""Admin API for entity-resolution accuracy and claim-coverage audits."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.ontology.identity_resolution import (
    collect_identity_resolution_accuracy_audit,
)

router = APIRouter(prefix="/admin/entity-resolution-audit", tags=["admin", "ontology"])


class EntityResolutionAuditRequest(BaseModel):
    project_id: uuid.UUID
    entity_type_names: list[str] = Field(default_factory=list)
    repair_source_identity_definitions: bool = False
    sync_source_defined_contracts: bool = False
    backfill_source_claims: bool = False
    sample_size: int = Field(default=5, ge=0, le=100)


class EntityResolutionAuditRead(BaseModel):
    project: dict[str, Any] | None
    options: dict[str, Any] = Field(default_factory=dict)
    summary: dict[str, Any] = Field(default_factory=dict)
    entity_types: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None


@router.post("", response_model=EntityResolutionAuditRead)
def collect_entity_resolution_audit(
    body: EntityResolutionAuditRequest,
    user: AuthUser = Depends(get_current_user),
) -> EntityResolutionAuditRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(
            session,
            body.project_id,
            user,
            required_capability="ontology.identity_resolution.configure",
        )
        project = verify_project_access(session, body.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        payload = collect_identity_resolution_accuracy_audit(
            session,
            tenant_id=scoped_tenant_id,
            project_id=project.id,
            entity_type_names=body.entity_type_names,
            repair_source_identity_definitions=body.repair_source_identity_definitions,
            sync_source_defined_contracts=body.sync_source_defined_contracts,
            backfill_source_claims=body.backfill_source_claims,
            sample_size=body.sample_size,
        )
        if (
            body.repair_source_identity_definitions
            or body.sync_source_defined_contracts
            or body.backfill_source_claims
        ):
            session.commit()
        return EntityResolutionAuditRead(**payload)
