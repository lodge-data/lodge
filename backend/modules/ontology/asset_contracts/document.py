"""Document ontology contract compiler."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.batch_context import OntologyContractBatchContext
from backend.modules.ontology.asset_contracts.resolution import (
    _enabled_relationship_type_ids_for_entities,
    _relationship_component,
    _resolution_components,
    _resolution_contracts_for_entity_types,
    _resolution_contracts_for_project,
)
from backend.modules.ontology.asset_contracts.types import (
    CONTRACT_MODE_ENTITIES_ONLY,
    ENTITY_RESOLUTION_CONTRACT_WILDCARD,
    OntologyAssetContract,
    OntologyContractComponent,
    OntologyContractMode,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY,
)


def _compile_document_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    source_asset_id: uuid.UUID,
    target_asset_key: str,
    requested_mode: OntologyContractMode | None,
    allowed_entity_types: tuple[str, ...] = (),
    allowed_relationship_types: tuple[str, ...] = (),
    batch_context: OntologyContractBatchContext | None = None,
) -> OntologyAssetContract:
    mode = requested_mode or CONTRACT_MODE_ENTITIES_ONLY
    components: list[OntologyContractComponent] = []
    document = (
        batch_context.document(source_asset_id)
        if batch_context is not None
        else session.get(Document, source_asset_id)
    )
    if document is None or document.archived_at is not None or document.deleted_at is not None:
        components.append(
            OntologyContractComponent(
                key="entity_extraction_config",
                required=True,
                status="missing",
                reason="Document is missing, archived, or deleted.",
            )
        )
    elif not (
        batch_context.has_active_agent
        if batch_context is not None
        else _has_active_agent(session)
    ):
        components.append(
            OntologyContractComponent(
                key="entity_extraction_config",
                required=True,
                status="missing",
                reason="Document ontology extraction requires an active agent model.",
            )
        )
    else:
        components.append(
            OntologyContractComponent(
                key="entity_extraction_config",
                required=True,
                status="configured",
                reason="Document entity extraction has an active agent model.",
            )
        )
    components.append(
        OntologyContractComponent(
            key="profile_consolidation",
            required=True,
            status="configured",
            reason="Profiles materialize after document entity extraction.",
        )
    )
    if allowed_entity_types:
        resolution_contracts = (
            batch_context.resolution_contracts_for_entity_types(allowed_entity_types)
            if batch_context is not None
            else _resolution_contracts_for_entity_types(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                entity_types=allowed_entity_types,
            )
        )
        components.extend(
            _resolution_components(
                entity_types=allowed_entity_types,
                contracts=resolution_contracts,
            )
        )
    else:
        resolution_contracts = (
            batch_context.resolution_contracts_for_project()
            if batch_context is not None
            else _resolution_contracts_for_project(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
            )
        )
        wildcard_resolution = resolution_contracts.get(
            ENTITY_RESOLUTION_CONTRACT_WILDCARD
        )
        components.append(
            OntologyContractComponent(
                key="entity_resolution:*",
                required=True,
                status="configured" if wildcard_resolution is not None else "missing",
                reason=(
                    "Wildcard entity resolution contract is configured for document extraction."
                    if wildcard_resolution is not None
                    else (
                        "Document extraction needs a wildcard entity resolution contract "
                        "because extracted entity types are source-defined."
                    )
                ),
            )
        )
    if project_id is None:
        inferred_relationship_types: tuple[uuid.UUID, ...] = ()
    elif batch_context is not None:
        inferred_relationship_types = batch_context.enabled_relationship_type_ids_for_entities(
            entity_types=allowed_entity_types or (ENTITY_RESOLUTION_CONTRACT_WILDCARD,),
            relationship_types=allowed_relationship_types,
        )
    else:
        inferred_relationship_types = _enabled_relationship_type_ids_for_entities(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_types=allowed_entity_types or (ENTITY_RESOLUTION_CONTRACT_WILDCARD,),
            relationship_types=allowed_relationship_types,
        )
    relationship_projectors = (DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY,)
    components.append(
        _relationship_component(
            mode=mode,
            explicit_relationship_projectors=relationship_projectors,
            inferred_relationship_type_ids=inferred_relationship_types,
        )
    )
    components.append(
        OntologyContractComponent(
            key="stale_cleanup",
            required=True,
            status="configured",
            reason="Document ontology projections use source-scoped cleanup.",
        )
    )
    return OntologyAssetContract(
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=source_asset_id,
        target_asset_key=target_asset_key,
        mode=mode,
        components=tuple(components),
        emitted_entity_types=allowed_entity_types or ("*",),
        resolution_contracts=resolution_contracts,
        relationship_projectors=relationship_projectors,
        inferred_relationship_type_ids=inferred_relationship_types,
        allowed_entity_types=allowed_entity_types,
        allowed_relationship_types=allowed_relationship_types,
    )


def _has_active_agent(session: Session) -> bool:
    import backend.modules.ontology.asset_contracts.service as contract_surface

    return bool(contract_surface.has_active_agent(session))


__all__ = ["_compile_document_contract"]
