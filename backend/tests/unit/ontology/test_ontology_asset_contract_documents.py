"""Document contract tests for asset-border ontology compilation."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.service import (
    CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
    compile_ontology_contract,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY,
)
from backend.tests.unit.ontology.ontology_asset_contract_test_helpers import _relationship_component

pytestmark = pytest.mark.unit


def test_document_contract_uses_project_default_policy_and_resolution(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Dieselgate complaint",
        source_path="/courtlistener/complaint.txt",
        chunk_count=3,
    )
    db_session.add(document)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=None,
            target_asset_key="entities",
            mode="immediate",
            metadata_json={
                "ontology_contract_mode": "entities_only",
                "entity_type_scope": "unbounded",
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
        )
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        target_asset_key="entities",
    )

    assert contract.mode == "entities_only"
    assert contract.blocking_errors == ()
    assert contract.resolution_contracts["*"].source == "contract"


def test_document_contract_requires_wildcard_resolution_for_source_defined_entities(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Open-ended complaint",
        source_path="/courtlistener/open-ended-complaint.txt",
        chunk_count=3,
    )
    db_session.add(document)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=document.id,
            target_asset_key="entities",
            metadata_json={
                "ontology_contract_mode": "entities_only",
                "entity_type_scope": "unbounded",
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
        )
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        target_asset_key="entities",
    )

    resolution_component = next(
        component for component in contract.components if component.key == "entity_resolution:*"
    )
    assert resolution_component.status == "missing"
    assert contract.resolution_contracts["person"].source == "contract"
    assert contract.blocking_errors == (
        "Document extraction needs a wildcard entity resolution contract "
        "because extracted entity types are source-defined.",
    )


def test_document_contract_uses_project_inferred_relationship_default(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Consent decree",
        source_path="/courtlistener/consent-decree.txt",
        chunk_count=5,
    )
    relationship_type = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="related_to",
        display_name="Related to",
        from_entity_type="*",
        to_entity_type="*",
        cardinality="many_to_many",
        inference_enabled=True,
    )
    db_session.add(document)
    db_session.add(relationship_type)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=None,
            target_asset_key="entities",
            mode="immediate",
            metadata_json={
                "ontology_contract_mode": CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
                "entity_type_scope": "unbounded",
                "relationship_type_scope": "unbounded",
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
        )
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        target_asset_key="entities",
    )

    relationship_component = _relationship_component(contract)
    assert relationship_component.status == "configured"
    assert contract.blocking_errors == ()
    assert contract.inferred_relationship_type_ids == (relationship_type.id,)


def test_document_contract_declares_document_relationship_projector(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Contract complaint",
        source_path="/courtlistener/contract-complaint.txt",
        chunk_count=5,
    )
    db_session.add(document)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=None,
            target_asset_key="entities",
            mode="immediate",
            metadata_json={
                "ontology_contract_mode": CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
                "entity_type_scope": "unbounded",
                "relationship_type_scope": "unbounded",
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
        )
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        target_asset_key="entities",
    )

    relationship_component = _relationship_component(contract)
    assert relationship_component.status == "configured"
    assert relationship_component.reason == "1 relationship projector(s) are configured."
    assert contract.blocking_errors == ()
    assert contract.relationship_projectors == (DOCUMENT_DECLARED_RELATIONSHIP_PROJECTOR_KEY,)
    assert contract.inferred_relationship_type_ids == ()


def test_document_contract_wildcard_entities_use_all_project_inferred_relationships(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Consent decree",
        source_path="/courtlistener/consent-decree.txt",
        chunk_count=5,
    )
    relationship_type = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="alleges",
        display_name="Alleges",
        from_entity_type="court_filing",
        to_entity_type="legal_claim",
        cardinality="many_to_many",
        inference_enabled=True,
    )
    db_session.add(document)
    db_session.add(relationship_type)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=None,
            target_asset_key="entities",
            mode="immediate",
            metadata_json={
                "ontology_contract_mode": CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
                "entity_type_scope": "unbounded",
                "relationship_type_scope": "unbounded",
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
        )
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        target_asset_key="entities",
    )

    relationship_component = _relationship_component(contract)
    assert relationship_component.status == "configured"
    assert contract.blocking_errors == ()
    assert contract.inferred_relationship_type_ids == (relationship_type.id,)


def test_document_contract_scopes_extracted_types_and_relationships(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Parish homepage",
        source_path="/churches/saint-mary.html",
        chunk_count=5,
    )
    parish_priest = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="served_by",
        display_name="Served by",
        from_entity_type="church",
        to_entity_type="priest",
        cardinality="many_to_many",
        inference_enabled=True,
    )
    unrelated = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="ordered",
        display_name="Ordered",
        from_entity_type="order",
        to_entity_type="print",
        cardinality="many_to_many",
        inference_enabled=True,
    )
    db_session.add(document)
    db_session.add_all([parish_priest, unrelated])
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=None,
            target_asset_key="entities",
            mode="immediate",
            metadata_json={
                "ontology_contract_mode": CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
                "allowed_entity_types": ["church", "priest"],
                "allowed_relationship_types": ["served_by"],
            },
        )
    )
    db_session.add_all(
        [
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="church",
            ),
            EntityResolutionContract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name="priest",
            ),
        ]
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        target_asset_key="entities",
    )

    assert contract.emitted_entity_types == ("church", "priest")
    assert contract.allowed_entity_types == ("church", "priest")
    assert contract.allowed_relationship_types == ("served_by",)
    assert set(contract.resolution_contracts) == {"church", "priest"}
    assert contract.inferred_relationship_type_ids == (parish_priest.id,)
    assert contract.blocking_errors == ()


def test_document_contract_scoped_entities_require_matching_resolution_contracts(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Parish homepage",
        source_path="/churches/saint-mary.html",
        chunk_count=5,
    )
    db_session.add(document)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="document",
            source_asset_id=None,
            target_asset_key="entities",
            mode="immediate",
            metadata_json={
                "ontology_contract_mode": "entities_only",
                "allowed_entity_types": ["church", "priest"],
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="church",
        )
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        target_asset_key="entities",
    )

    assert "church" in contract.resolution_contracts
    assert "priest" not in contract.resolution_contracts
    assert ("No entity resolution contract is configured for priest.") in contract.blocking_errors
