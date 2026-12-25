"""Create route for admin entity-resolution contracts."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.admin_entity.resolution_contracts.contracts import (
    EntityResolutionContractCreate,
    EntityResolutionContractRead,
)
from backend.api.admin_entity.resolution_contracts.serialization import _contract_to_read
from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.ontology.identity_resolution import (
    InvalidResolutionContractError,
)
from backend.modules.ontology.identity_resolution.contract_admin import (
    create_resolution_contract,
)

router = APIRouter()


@router.post("", response_model=EntityResolutionContractRead, status_code=status.HTTP_201_CREATED)
def create_entity_resolution_contract(
    body: EntityResolutionContractCreate,
    user: AuthUser = Depends(get_current_user),
) -> EntityResolutionContractRead:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(
            session,
            body.project_id,
            user,
            required_capability="ontology.identity_resolution.configure",
        )
        project = verify_project_access(session, body.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        try:
            row = create_resolution_contract(
                session,
                tenant_id=scoped_tenant_id,
                project_id=body.project_id,
                entity_type_name=body.entity_type_name,
                strategy=body.strategy,
                resolution_profile=body.resolution_profile,
                hard_identifier_namespaces=body.hard_identifier_namespaces,
                weak_identifier_namespaces=body.weak_identifier_namespaces,
                identifier_role_config=body.identifier_role_config,
                composite_key_config=body.composite_key_config.as_stored(),
                splink_blocking_config=body.splink_blocking_config.as_stored(),
                splink_comparison_config=body.splink_comparison_config,
                cannot_link_rules=[rule.as_stored() for rule in body.cannot_link_rules],
                survivorship_policy=body.survivorship_policy,
                candidate_storage_policy=body.candidate_storage_policy.as_stored(),
                qa_sample_size=body.qa_sample_size,
                auto_apply_confidence=body.auto_apply_confidence,
                review_mode=body.review_mode,
                activation_gate_config=body.activation_gate_config.as_stored(),
                cluster_validation_policy=body.cluster_validation_policy,
                metadata_json=body.metadata_json,
                actor_id=actor_id,
            )
        except InvalidResolutionContractError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        return _contract_to_read(row)
