"""Public ontology asset contract compiler."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session

from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.batch_context import OntologyContractBatchContext
from backend.modules.ontology.asset_contracts.document import _compile_document_contract
from backend.modules.ontology.asset_contracts.tabular import _compile_datatable_contract
from backend.modules.ontology.asset_contracts.types import (
    CONTRACT_MODE_DISABLED,
    OntologyAssetContract,
    OntologyContractComponent,
)
from backend.modules.ontology.asset_contracts.utils import (
    _asset_kind_from_event,
    _contract_allowed_types_from_policy_row,
    _contract_mode_from_policy_row,
    _default_target_asset_key,
    _load_projection_policy_row,
)
from backend.modules.ontology.projection.runner import (
    PROJECTION_POLICY_DISABLED,
    ResolvedOntologyProjectionPolicy,
    normalize_projection_policy_mode,
    resolve_projection_policy,
    resolve_projection_policy_for_event,
)


def compile_ontology_contract_for_event(
    session: Session,
    event: DomainEvent,
    *,
    target_asset_key: Optional[str] = None,
    resolved_policy: ResolvedOntologyProjectionPolicy | None = None,
) -> OntologyAssetContract:
    if event.asset_id is None:
        raise ValueError("materialization event has no asset_id")
    source_kind = _asset_kind_from_event(event)
    return compile_ontology_contract(
        session,
        project_id=event.project_id,
        source_asset_kind=source_kind,
        source_asset_id=event.asset_id,
        target_asset_key=target_asset_key or _default_target_asset_key(source_kind),
        event=event,
        resolved_policy=resolved_policy,
    )


def compile_ontology_contract(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    source_asset_kind: AssetKind,
    source_asset_id: uuid.UUID,
    target_asset_key: str,
    event: DomainEvent | None = None,
    batch_context: OntologyContractBatchContext | None = None,
    resolved_policy: ResolvedOntologyProjectionPolicy | None = None,
) -> OntologyAssetContract:
    if resolved_policy is not None and resolved_policy.target_asset_key != target_asset_key:
        raise ValueError("resolved projection policy target does not match contract target")
    # The project is the tenant authority for every config row this compiler
    # reads (projection policies, resolution contracts, relationship types).
    # Source rows (documents, events, datatables) may predate tenancy with a
    # NULL tenant_id; trusting a caller-supplied source-row tenant silently
    # hid all tenanted config (policy fell back to entities_only, resolution
    # contracts came back empty), so the compiler derives the tenant itself
    # and callers cannot pass one.
    tenant_id = get_project_tenant_id(session, project_id) if project_id is not None else None
    row: OntologyProjectionPolicy | None
    if batch_context is not None:
        if event is not None:
            raise ValueError("batch_context cannot be combined with event-based policy resolution")
        row = batch_context.policy_row(
            source_asset_kind=source_asset_kind.value,
            source_asset_id=source_asset_id,
            target_asset_key=target_asset_key,
        )
        if row is None:
            policy_mode = normalize_projection_policy_mode(None)
        elif not row.enabled:
            policy_mode = PROJECTION_POLICY_DISABLED
        else:
            policy_mode = normalize_projection_policy_mode(row.mode)
        if policy_mode == PROJECTION_POLICY_DISABLED:
            return _policy_disabled_contract(
                source_asset_kind=source_asset_kind,
                source_asset_id=source_asset_id,
                target_asset_key=target_asset_key,
            )
    else:
        if event is not None:
            policy = resolved_policy or resolve_projection_policy_for_event(
                session, event, target_asset_key=target_asset_key
            )
        else:
            policy = resolved_policy or resolve_projection_policy(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                source_asset_kind=source_asset_kind,
                source_asset_id=source_asset_id,
                target_asset_key=target_asset_key,
            )
        if policy.mode == PROJECTION_POLICY_DISABLED:
            return _policy_disabled_contract(
                source_asset_kind=source_asset_kind,
                source_asset_id=source_asset_id,
                target_asset_key=target_asset_key,
            )
        row = policy.policy_row or _load_projection_policy_row(session, policy.row_id)
    if source_asset_kind == AssetKind.DOCUMENT:
        from backend.modules.ontology.asset_contracts.document_scope import configuration_errors

        errors = configuration_errors(row)
        if errors:
            return OntologyAssetContract(
                source_asset_kind=source_asset_kind.value,
                source_asset_id=source_asset_id,
                target_asset_key=target_asset_key,
                mode=_contract_mode_from_policy_row(row) or "entities_only",
                components=tuple(
                    OntologyContractComponent(
                        key="document_extraction_configuration",
                        required=True,
                        status="missing",
                        reason=reason,
                    )
                    for reason in errors
                ),
            )
    requested_mode = _contract_mode_from_policy_row(row)
    allowed_entity_types, allowed_relationship_types = _contract_allowed_types_from_policy_row(row)
    if source_asset_kind == AssetKind.DATATABLE:
        return _compile_datatable_contract(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            source_asset_id=source_asset_id,
            target_asset_key=target_asset_key,
            requested_mode=requested_mode,
            projection_policy_row=row,
            batch_context=batch_context,
        )
    if source_asset_kind == AssetKind.DOCUMENT:
        return _compile_document_contract(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            source_asset_id=source_asset_id,
            target_asset_key=target_asset_key,
            requested_mode=requested_mode,
            allowed_entity_types=allowed_entity_types,
            allowed_relationship_types=allowed_relationship_types,
            batch_context=batch_context,
        )

    return OntologyAssetContract(
        source_asset_kind=source_asset_kind.value,
        source_asset_id=source_asset_id,
        target_asset_key=target_asset_key,
        mode=CONTRACT_MODE_DISABLED,
        components=(
            OntologyContractComponent(
                key="ontology_policy",
                required=False,
                status="disabled",
                reason=f"Ontology contracts are not defined for {source_asset_kind.value} assets.",
            ),
        ),
    )


def _policy_disabled_contract(
    *,
    source_asset_kind: AssetKind,
    source_asset_id: uuid.UUID,
    target_asset_key: str,
) -> OntologyAssetContract:
    return OntologyAssetContract(
        source_asset_kind=source_asset_kind.value,
        source_asset_id=source_asset_id,
        target_asset_key=target_asset_key,
        mode=CONTRACT_MODE_DISABLED,
        components=(
            OntologyContractComponent(
                key="ontology_policy",
                required=False,
                status="disabled",
                reason="Ontology projection is disabled for this asset.",
            ),
        ),
    )


__all__ = ["compile_ontology_contract", "compile_ontology_contract_for_event"]
