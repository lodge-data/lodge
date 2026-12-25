from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyProfile,
)
from backend.modules.ontology.tabular_mapping.proposals import (
    generate_tabular_ontology_proposal,
)
from backend.modules.ontology.tabular_mapping.sources.clinicaltrials import (
    _clinicaltrials_gov_mapping_config,
    clinicaltrials_gov_source_identity_definition,
)
from backend.modules.ontology.tabular_mapping.sources.identity_repair import (
    repair_source_identity_definitions_for_project,
)

pytestmark = pytest.mark.unit


def test_clinicaltrials_intervention_source_identity_uses_trial_row_key() -> None:
    table = DataTable(
        tenant_id=None,
        project_id=uuid.uuid4(),
        display_name="ClinicalTrials GLP-1 Batch 001 Interventions",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "nct_id", "type": "TEXT"},
            {"name": "intervention_index", "type": "BIGINT"},
            {"name": "intervention_name", "type": "TEXT"},
            {"name": "description", "type": "TEXT"},
        ],
        row_count=0,
        source_path="clinicaltrials_gov:batch-001:interventions",
    )

    definition = clinicaltrials_gov_source_identity_definition(table)

    assert definition is not None
    assert definition["source_kind"] == "clinicaltrials_gov"
    assert definition["table_key"] == "interventions"
    assert definition["entity_type"] == "clinical_intervention"
    assert definition["identity_columns"] == ["nct_id", "intervention_index"]
    assert definition["repair_identity_columns"] is True
    assert definition["identity_resolution"] == {
        "composite_from_identity_columns": True,
        "identifier_claims": [
            {
                "namespace": "nct_id",
                "column": "nct_id",
                "role": "composite_component",
            }
        ],
    }


def test_repair_updates_legacy_clinicaltrials_intervention_identity_columns(
    db_session: Session,
    project: Project,
) -> None:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="ClinicalTrials GLP-1 Batch 001 Interventions",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "nct_id", "type": "TEXT"},
            {"name": "study_title", "type": "TEXT"},
            {"name": "intervention_index", "type": "BIGINT"},
            {"name": "intervention_type", "type": "TEXT"},
            {"name": "intervention_name", "type": "TEXT"},
            {"name": "description", "type": "TEXT"},
            {"name": "arm_group_labels", "type": "TEXT"},
            {"name": "other_names", "type": "TEXT"},
            {"name": "synced_at", "type": "TEXT"},
        ],
        row_count=0,
        source_path="clinicaltrials_gov:batch-001:interventions",
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Clinical Trial Intervention",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": "clinical_intervention",
            "identity_columns": ["intervention_name"],
            "name_column": "intervention_name",
            "property_mappings": [
                {"property": "description", "column": "description", "type": "string"},
            ],
            "relationship_mappings": [],
            "aggregation": "row_per_entity",
        },
    )
    db_session.add(mapping)
    db_session.commit()

    result = repair_source_identity_definitions_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["clinical_intervention"],
    )

    db_session.refresh(mapping)
    assert result["mappings_repaired"] == 1
    assert result["repairs"][0]["identity_columns_repaired"] is True
    assert mapping.mapping_config["identity_columns"] == ["nct_id", "intervention_index"]
    assert mapping.mapping_config["identity_resolution"] == {
        "composite_from_identity_columns": True,
        "identifier_claims": [
            {
                "namespace": "nct_id",
                "column": "nct_id",
                "role": "composite_component",
            }
        ],
    }
    contract = ir.compile_tabular_source_identity_contract(
        mapping_config=mapping.mapping_config,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
    )
    assert contract is not None
    assert contract.composite_key_config["keys"][0]["components"] == [
        {"kind": "source_asset_id"},
        {"kind": "identifier", "namespace": "nct_id"},
        {"kind": "property", "path": ["_tabular", "identity", "intervention_index"]},
    ]


def test_clinicaltrials_intervention_mapping_config_carries_identity_resolution(
    db_session: Session,
    project: Project,
) -> None:
    table, profile = _clinicaltrials_intervention_table_and_profile(db_session, project)

    config = _clinicaltrials_gov_mapping_config(
        db_session,
        datatable=table,
        profile=profile,
        tenant_id=project.tenant_id,
    )

    assert config is not None
    assert config["identity_columns"] == ["nct_id", "intervention_index"]
    assert config["name_column"] == "intervention_name"
    assert config["identity_resolution"] == {
        "composite_from_identity_columns": True,
        "identifier_claims": [
            {
                "namespace": "nct_id",
                "column": "nct_id",
                "role": "composite_component",
            }
        ],
    }


def test_clinicaltrials_intervention_proposal_preserves_identity_resolution(
    db_session: Session,
    project: Project,
) -> None:
    table, profile = _clinicaltrials_intervention_table_and_profile(db_session, project)

    proposal = generate_tabular_ontology_proposal(
        db_session,
        datatable=table,
        profile=profile,
        tenant_id=project.tenant_id,
        actor_id=None,
    )

    assert proposal.mapping_config["identity_columns"] == ["nct_id", "intervention_index"]
    assert proposal.mapping_config["identity_resolution"] == {
        "composite_from_identity_columns": True,
        "identifier_claims": [
            {
                "namespace": "nct_id",
                "column": "nct_id",
                "role": "composite_component",
            }
        ],
    }


def _clinicaltrials_intervention_table_and_profile(
    session: Session,
    project: Project,
) -> tuple[DataTable, TabularOntologyProfile]:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="ClinicalTrials GLP-1 Batch 001 Interventions",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "nct_id", "type": "TEXT"},
            {"name": "intervention_index", "type": "BIGINT"},
            {"name": "intervention_name", "type": "TEXT"},
            {"name": "description", "type": "TEXT"},
        ],
        row_count=12,
        source_path="clinicaltrials_gov:batch-001:interventions",
    )
    session.add(table)
    session.flush()
    profile = TabularOntologyProfile(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        schema_fingerprint="test-schema",
        profile_fingerprint="test-profile",
        row_count=12,
        column_profiles=[
            {"name": "nct_id", "property_type": "string"},
            {"name": "intervention_index", "property_type": "number"},
            {"name": "intervention_name", "property_type": "string"},
            {"name": "description", "property_type": "string"},
        ],
    )
    session.add(profile)
    session.flush()
    return table, profile
