"""List route for admin entity-resolution contracts."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlmodel import Session, col, select

from backend.api.admin_entity.resolution_contracts.contracts import (
    EntityResolutionContractRead,
    ResolutionScoringModelRead,
    ResolutionScoringOptionsRead,
)
from backend.api.admin_entity.resolution_contracts.serialization import _contract_to_read
from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    EntityResolutionContract,
)
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution import InvalidResolutionContractError
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    compile_tabular_identifier_claim_specs,
)

router = APIRouter()


@router.get("/scoring-options", response_model=ResolutionScoringOptionsRead)
def list_resolution_scoring_options(
    project_id: uuid.UUID = Query(),
    entity_type_name: Optional[str] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> ResolutionScoringOptionsRead:
    """Describe scorer choices without exposing deployment locations or credentials."""

    with get_session() as session:
        verify_project_capability(
            session,
            project_id,
            user,
            required_capability="ontology.identity_resolution.read",
        )
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or get_tenant_id()
        identifier_namespaces = (
            _resolution_identifier_namespaces(
                session,
                project_id=project_id,
                tenant_id=scoped_tenant_id,
                entity_type_name=entity_type_name,
            )
            if entity_type_name
            else []
        )

    from backend.modules.ontology.identity_resolution.scoring_models import (
        list_ready_resolution_models,
    )

    with get_session() as session:
        models = list_ready_resolution_models(
            session,
            project_id=project_id,
        )
    if not models:
        return ResolutionScoringOptionsRead(
            configured_model_status="not_configured",
            identifier_namespaces=identifier_namespaces,
        )
    return ResolutionScoringOptionsRead(
        configured_model_status="ready",
        identifier_namespaces=identifier_namespaces,
        configured_models=[
            ResolutionScoringModelRead(
                id=model.model_id,
                display_name=model.display_name,
                render_version=model.render_version,
                served_model_id=model.served_model_id,
                model_version_id=model.model_version_id,
                deployment_id=model.deployment_id,
                model_card_id=model.model_card_id,
                is_default=model.is_default,
            )
            for model in models
        ],
    )


def _resolution_identifier_namespaces(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type_name: str,
) -> list[str]:
    """Return identifier namespaces evidenced by this type's live project data."""

    normalized_type = entity_type_name.strip().lower()
    if not normalized_type:
        return []

    claim_stmt = select(col(EntityIdentifierClaim.namespace_name)).where(
        col(EntityIdentifierClaim.project_id) == project_id,
        col(EntityIdentifierClaim.entity_type_name) == normalized_type,
        col(EntityIdentifierClaim.revoked_at).is_(None),
        branch_scope_clause(EntityIdentifierClaim),
    )
    mapping_stmt = select(TabularOntologyMapping).where(
        col(TabularOntologyMapping.project_id) == project_id,
        col(TabularOntologyMapping.status) == "active",
        branch_scope_clause(TabularOntologyMapping),
    )
    if tenant_id is None:
        claim_stmt = claim_stmt.where(col(EntityIdentifierClaim.tenant_id).is_(None))
        mapping_stmt = mapping_stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        claim_stmt = claim_stmt.where(col(EntityIdentifierClaim.tenant_id) == tenant_id)
        mapping_stmt = mapping_stmt.where(col(TabularOntologyMapping.tenant_id) == tenant_id)

    names = {str(name).strip() for name in session.exec(claim_stmt) if str(name).strip()}
    for mapping in session.exec(mapping_stmt):
        config = mapping.mapping_config or {}
        if str(config.get("entity_type") or "").strip().lower() != normalized_type:
            continue
        try:
            specs = compile_tabular_identifier_claim_specs(config)
        except InvalidResolutionContractError:
            # A stale mapping must not take down the setup wizard. Valid claims
            # from that mapping are still represented by the query above.
            continue
        names.update(spec.namespace_name for spec in specs if spec.namespace_name)
    return sorted(names)


@router.get("", response_model=list[EntityResolutionContractRead])
def list_entity_resolution_contracts(
    project_id: uuid.UUID = Query(),
    entity_type_name: Optional[str] = Query(default=None),
    include_disabled: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[EntityResolutionContractRead]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(
            session,
            project_id,
            user,
            required_capability="ontology.identity_resolution.read",
        )
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        stmt = select(EntityResolutionContract).where(
            col(EntityResolutionContract.project_id) == project_id
        )
        if scoped_tenant_id is None:
            stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(EntityResolutionContract.tenant_id) == scoped_tenant_id)
        if entity_type_name:
            stmt = stmt.where(
                col(EntityResolutionContract.entity_type_name) == entity_type_name.strip().lower()
            )
        if not include_disabled:
            stmt = stmt.where(col(EntityResolutionContract.enabled).is_(True))
        rows = session.exec(
            stmt.order_by(
                col(EntityResolutionContract.entity_type_name),
                col(EntityResolutionContract.version).desc(),
            )
        ).all()
        return [_contract_to_read(row) for row in rows]
