"""Update route for admin entity-resolution contracts."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException

from backend.api.admin_entity.resolution_contracts.contracts import (
    EntityResolutionContractRead,
    EntityResolutionContractUpdate,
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
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution import (
    InvalidResolutionContractError,
    default_activation_gate_config_for_strategy,
    metadata_with_resolution_profile,
    normalize_resolution_profile,
    resolution_profile_from_metadata,
    validate_blocking_config,
    validate_resolution_contract,
)
from backend.modules.ontology.identity_resolution.candidates.property_conflicts import (
    validate_property_conflict_rules,
)
from backend.modules.ontology.identity_resolution.contract_admin import supersede_contract
from backend.modules.ontology.identity_resolution.contracts_blocking import (
    ensure_semantic_blocking_lane,
)
from backend.modules.ontology.identity_resolution.related_entity_types import (
    require_defined_related_entity_types,
)
from backend.modules.project_branches.scope_refusals import cross_scope_write_detail

router = APIRouter()


@router.patch("/{contract_id}", response_model=EntityResolutionContractRead)
def patch_entity_resolution_contract(
    contract_id: uuid.UUID,
    body: EntityResolutionContractUpdate,
    user: AuthUser = Depends(get_current_user),
    branch_id: uuid.UUID | None = Header(default=None, alias="X-Lodge-Branch-Id"),
) -> EntityResolutionContractRead:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        current = session.get(EntityResolutionContract, contract_id)
        if current is None:
            raise HTTPException(status_code=404, detail="entity resolution contract not found")
        if current.project_id is None:
            raise HTTPException(status_code=404, detail="entity resolution contract not found")
        verify_project_capability(
            session,
            current.project_id,
            user,
            required_capability="ontology.identity_resolution.configure",
        )
        project = verify_project_access(session, current.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        if current.tenant_id != scoped_tenant_id:
            raise HTTPException(status_code=404, detail="entity resolution contract not found")
        hard = (
            body.hard_identifier_namespaces
            if body.hard_identifier_namespaces is not None
            else current.hard_identifier_namespaces
        )
        weak = (
            body.weak_identifier_namespaces
            if body.weak_identifier_namespaces is not None
            else current.weak_identifier_namespaces
        )
        strategy = body.strategy if body.strategy is not None else current.strategy
        qa_sample_size = (
            body.qa_sample_size if body.qa_sample_size is not None else current.qa_sample_size
        )
        auto_apply_confidence = (
            body.auto_apply_confidence
            if body.auto_apply_confidence is not None
            else current.auto_apply_confidence
        )
        review_mode = body.review_mode if body.review_mode is not None else current.review_mode
        role_config = (
            body.identifier_role_config
            if body.identifier_role_config is not None
            else current.identifier_role_config
        )
        composite_key_config = (
            body.composite_key_config.as_stored()
            if body.composite_key_config is not None
            else current.composite_key_config
        )
        activation_gate_config = default_activation_gate_config_for_strategy(
            strategy,
            body.activation_gate_config.as_stored()
            if body.activation_gate_config is not None
            else current.activation_gate_config,
        )
        try:
            resolution_profile = (
                normalize_resolution_profile(body.resolution_profile)
                if body.resolution_profile is not None
                else resolution_profile_from_metadata(
                    current.metadata_json, strategy=current.strategy
                )
            )
            hard, weak, role_config, composite_key_config = validate_resolution_contract(
                entity_type_name=current.entity_type_name,
                hard_identifier_namespaces=hard,
                weak_identifier_namespaces=weak,
                strategy=strategy,
                qa_sample_size=qa_sample_size,
                auto_apply_confidence=auto_apply_confidence,
                review_mode=review_mode,
                identifier_role_config=role_config,
                composite_key_config=composite_key_config,
                activation_gate_config=activation_gate_config,
            )
            if body.composite_key_config is not None:
                require_defined_related_entity_types(
                    session,
                    project_id=current.project_id,
                    composite_key_config=composite_key_config,
                )
            blocking_config = ensure_semantic_blocking_lane(
                session,
                project_id=current.project_id,
                strategy=strategy,
                blocking_config=(
                    body.splink_blocking_config.as_stored()
                    if body.splink_blocking_config is not None
                    else dict(current.splink_blocking_config or {})
                ),
            )
            validate_blocking_config(blocking_config)
            cannot_link_rules = (
                [rule.as_stored() for rule in body.cannot_link_rules]
                if body.cannot_link_rules is not None
                else None
            )
            validate_property_conflict_rules(
                cannot_link_rules
                if cannot_link_rules is not None
                else list(current.cannot_link_rules or [])
            )
        except InvalidResolutionContractError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if body.enabled is False:
            # A branch cannot represent "Main's contract is off": Main's enabled
            # row stays in force for the branch. Only its own version can be
            # switched off here.
            refusal = cross_scope_write_detail(
                current, noun="entity resolution contract", action="disable it"
            )
            if refusal is not None:
                raise HTTPException(status_code=409, detail=refusal)
            current.enabled = False
            current.updated_by = actor_id
            session.add(current)
            session.commit()
            session.refresh(current)
            return _contract_to_read(current)

        metadata_json = metadata_with_resolution_profile(
            dict(body.metadata_json)
            if body.metadata_json is not None
            else dict(current.metadata_json or {}),
            resolution_profile=resolution_profile,
        )
        # The successor is a copy of the version being superseded plus the
        # fields this request actually set. Nothing is hand-listed, so a
        # column added to the contract cannot be reset to its default here --
        # which is how eight policy fields, and later every approved name
        # rule, were silently destroyed by a strategy edit.
        #
        # ``supersede_contract`` supersedes this scope's lineage rather than
        # the row the PK fetch returned. ``session.get`` ignores branch scope,
        # so inside a branch ``current`` can be Main's contract, and assigning
        # to it is refused by the branch write guard. A branch supersedes its
        # own lineage and leaves Main alone until merge; the successor still
        # outranks Main's row because versions are numbered across scopes.
        overrides: dict[str, Any] = {
            "strategy": strategy,
            "hard_identifier_namespaces": hard,
            "weak_identifier_namespaces": weak,
            "identifier_role_config": role_config,
            "composite_key_config": composite_key_config,
            "splink_blocking_config": blocking_config,
            "qa_sample_size": qa_sample_size,
            "auto_apply_confidence": auto_apply_confidence,
            "review_mode": review_mode,
            "activation_gate_config": activation_gate_config,
            "metadata_json": metadata_json,
            "updated_by": actor_id,
        }
        if body.splink_comparison_config is not None:
            overrides["splink_comparison_config"] = dict(body.splink_comparison_config)
        if cannot_link_rules is not None:
            overrides["cannot_link_rules"] = cannot_link_rules
        if body.survivorship_policy is not None:
            overrides["survivorship_policy"] = dict(body.survivorship_policy)
        if body.candidate_storage_policy is not None:
            overrides["candidate_storage_policy"] = body.candidate_storage_policy.as_stored()
        if body.cluster_validation_policy is not None:
            overrides["cluster_validation_policy"] = dict(body.cluster_validation_policy)
        row = supersede_contract(
            session,
            tenant_id=current.tenant_id,
            project_id=current.project_id,
            entity_type_name=current.entity_type_name,
            current=current,
            **overrides,
        )
        session.commit()
        session.refresh(row)
        return _contract_to_read(row)
