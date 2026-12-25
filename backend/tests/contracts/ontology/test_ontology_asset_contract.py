"""Datatable contract tests for asset-border ontology compilation."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.service import (
    CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
    TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS,
    TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY,
    compile_ontology_contract,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.tests.unit.ontology.ontology_asset_contract_test_helpers import _relationship_component

pytestmark = pytest.mark.unit


def test_datatable_contract_uses_project_wildcard_inferred_relationship_type(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Discern Identities",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "row_id", "type": "TEXT"}],
        row_count=253,
        source_filename="discern-identities.csv",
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
    db_session.add(table)
    db_session.add(relationship_type)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode="terminal_only",
            metadata_json={
                "ontology_contract_mode": CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
                TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY: (
                    TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS
                ),
                "agent_entity_types": ["person"],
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
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )

    relationship_component = _relationship_component(contract)
    assert relationship_component.status == "configured"
    assert contract.blocking_errors == ()
    assert contract.inferred_relationship_type_ids == (relationship_type.id,)


def test_datatable_row_agent_contract_requires_active_agent_model(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: False,
    )
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Discern Identities",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "row_id", "type": "TEXT"}],
        row_count=253,
        source_filename="discern-identities.csv",
    )
    db_session.add(table)
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode="terminal_only",
            metadata_json={
                "ontology_contract_mode": "entities_only",
                TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY: (
                    TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS
                ),
                "agent_entity_types": ["person"],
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
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )

    entity_component = next(
        component
        for component in contract.components
        if component.key == "entity_projection_config"
    )
    assert entity_component.status == "missing"
    assert contract.blocking_errors == (
        "Row-agent entity extraction requires an active agent model.",
    )


def test_datatable_contract_blocks_stale_active_mapping(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="ClinicalTrials Studies",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "nct_id", "type": "TEXT"}],
        pk_columns=[],
        row_count=1500,
    )
    db_session.add(table)
    db_session.flush()
    current_schema = schema_fingerprint(table)
    table.pk_columns = ["nct_id"]
    db_session.add(
        TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            version=1,
            status="active",
            name="ClinicalTrials Studies mapping",
            schema_fingerprint=current_schema,
            mapping_config={
                "entity_type": "clinical_trial",
                "identity_columns": ["nct_id"],
                "schema_fingerprint": current_schema,
                "relationship_mappings": [],
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="clinical_trial",
        )
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )

    entity_component = next(
        component
        for component in contract.components
        if component.key == "entity_projection_config"
    )
    assert entity_component.status == "stale"
    assert contract.blocking_errors == (
        "1 active tabular ontology mapping was approved against an older table schema. "
        "Refresh the profile and approve a current mapping before materialization.",
    )


def test_datatable_contract_reports_deactivated_unreadable_mapping(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="SEC EDGAR filings",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "accession_number", "type": "TEXT"}],
        pk_columns=[],
        row_count=267,
    )
    db_session.add(table)
    db_session.flush()
    fingerprint = schema_fingerprint(table)
    db_session.add(
        TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            version=1,
            status="superseded",
            name="SEC Filing",
            schema_fingerprint=fingerprint,
            mapping_config={
                "entity_type": "sec_filing",
                "identity_columns": ["cik", "accession_number"],
                "schema_fingerprint": fingerprint,
                "relationship_mappings": [],
                "_source_health": {
                    "status": "unreadable",
                    "action": "deactivated_unreadable_source",
                    "reason": "missing object-storage blob datatables/project/table.parquet",
                },
            },
        )
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )

    entity_component = next(
        component
        for component in contract.components
        if component.key == "entity_projection_config"
    )
    assert entity_component.status == "blocked"
    assert contract.blocking_errors == (
        "The latest tabular ontology mapping was deactivated because the DataTable "
        "source is unreadable: missing object-storage blob datatables/project/table.parquet",
    )


def test_datatable_contract_does_not_use_relationship_types_from_other_projects(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="People",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "row_id", "type": "TEXT"}],
        row_count=3,
        source_filename="people.csv",
    )
    other_project = Project(
        id=uuid.uuid4(),
        name="Other ontology project",
        owner_id=project.owner_id,
        tenant_id=project.tenant_id,
    )
    db_session.add_all([table, other_project])
    db_session.flush()
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=other_project.id,
            name="co_mentions",
            display_name="Co-mentions",
            from_entity_type="person",
            to_entity_type="person",
            cardinality="many_to_many",
            inference_enabled=True,
        )
    )
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode="terminal_only",
            metadata_json={
                "ontology_contract_mode": CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
                TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY: (
                    TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS
                ),
                "agent_entity_types": ["person"],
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
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )

    relationship_component = _relationship_component(contract)
    assert relationship_component.status == "missing"
    assert contract.inferred_relationship_type_ids == ()
    assert contract.blocking_errors == (
        "The contract requires relationships, but no relationship projector is configured.",
    )


def test_datatable_contract_does_not_use_resolution_policy_from_other_project(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="People",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "row_id", "type": "TEXT"}],
        row_count=3,
        source_filename="people.csv",
    )
    other_project = Project(
        id=uuid.uuid4(),
        name="Other ontology project",
        owner_id=project.owner_id,
        tenant_id=project.tenant_id,
    )
    db_session.add_all([table, other_project])
    db_session.flush()
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=table.id,
            target_asset_key="tabular_ontology",
            mode="terminal_only",
            metadata_json={
                "ontology_contract_mode": "entities_only",
                TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY: (
                    TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS
                ),
                "agent_entity_types": ["person"],
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=other_project.id,
            entity_type_name="person",
        )
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )

    resolution_component = next(
        component
        for component in contract.components
        if component.key == "entity_resolution:person"
    )
    assert resolution_component.status == "missing"
    assert contract.resolution_contracts == {}
    assert contract.blocking_errors == ("No entity resolution contract is configured for person.",)


def test_operational_types_do_not_require_an_entity_resolution_contract(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    """Queue items and cases are never resolved; demanding a contract blocked them."""
    from backend.models.knowledge.entity_type_definitions import (
        STRATUM_OPERATIONAL,
        EntityTypeDefinition,
    )

    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Mentions",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "row_id", "type": "TEXT"}],
        row_count=3,
        source_filename="mentions.csv",
    )
    db_session.add_all(
        [
            table,
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="mention",
                display_name="Mention",
                stratum=STRATUM_OPERATIONAL,
            ),
            OntologyProjectionPolicy(
                tenant_id=project.tenant_id,
                project_id=project.id,
                source_asset_kind="datatable",
                source_asset_id=table.id,
                target_asset_key="tabular_ontology",
                mode="terminal_only",
                metadata_json={
                    "ontology_contract_mode": "entities_only",
                    TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY: (
                        TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS
                    ),
                    "agent_entity_types": ["mention"],
                },
            ),
        ]
    )
    db_session.commit()

    contract = compile_ontology_contract(
        db_session,
        project_id=project.id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )

    resolution_component = next(
        component
        for component in contract.components
        if component.key == "entity_resolution:mention"
    )
    assert resolution_component.required is False
    assert resolution_component.status == "disabled"
    assert contract.blocking_errors == ()
