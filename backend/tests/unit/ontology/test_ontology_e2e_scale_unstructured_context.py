import uuid

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.e2e_scale.unstructured.context import (
    document_source_context_identifier_coverage,
    document_source_context_identifier_failure_samples,
    document_source_context_identifier_failures,
)


def test_source_context_identifier_coverage_uses_mapping_defined_context_namespace(
    db_session: Session,
    project: Project,
) -> None:
    sponsorship_mapping = _trial_sponsorship_mappings(db_session, project)
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Trial notes",
        source_path="source:nct:NCT12345678.txt",
    )
    sponsor = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Acme Research",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    run = _run(project, sponsorship_mapping)
    db_session.add_all([document, sponsor, run])
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=sponsorship_mapping.datatable_id,
            mapping_id=sponsorship_mapping.id,
            materialization_run_id=run.id,
            entity_id=None,
            row_key="sponsorship-1",
            identity_values={
                "nct_id": "NCT12345678",
                "sponsor_ror": "https://ror.org/03yrm5c26",
            },
            source_columns={"sponsor_name": "Acme Research"},
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=sponsorship_mapping.datatable_id,
        )
    )
    db_session.commit()

    missing_coverage = document_source_context_identifier_coverage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )
    failures = document_source_context_identifier_failure_samples(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        limit=5,
    )

    assert missing_coverage["specs"] == 1
    assert missing_coverage["document_entities_with_source_context"] == 1
    assert missing_coverage["unique_context_matches"] == 1
    assert missing_coverage["unique_context_matches_with_claims"] == 0
    assert missing_coverage["missing_source_context_identifier_claims"] == 1
    assert document_source_context_identifier_failures(missing_coverage) == [
        "document projection has "
        "1 unique source-context identifier match(es) without claim evidence"
    ]
    assert failures == [
        {
            "fact_mapping_id": str(sponsorship_mapping.id),
            "context_entity_type": "clinical_trial",
            "context_namespace_name": "nct_id",
            "context_column": "nct_id",
            "target_entity_type": "organization",
            "target_namespace_name": "ror_id",
            "target_id_column": "sponsor_ror",
            "target_name_column": "sponsor_name",
            "entity_id": str(sponsor.id),
            "document_id": str(document.id),
            "document_source_path": "source:nct:NCT12345678.txt",
            "canonical_name": "Acme Research",
            "context_value": "NCT12345678",
            "expected_namespace": "ror_id",
            "expected_identifier": "https://ror.org/03yrm5c26",
        }
    ]

    inserted = ir.backfill_document_context_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
    )
    db_session.commit()
    covered = document_source_context_identifier_coverage(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
    )

    assert inserted == 1
    assert covered["unique_context_matches"] == 1
    assert covered["unique_context_matches_with_claims"] == 1
    assert covered["missing_source_context_identifier_claims"] == 0
    assert document_source_context_identifier_failures(covered) == []


def _trial_sponsorship_mappings(
    session: Session,
    project: Project,
) -> TabularOntologyMapping:
    trial_table = _datatable(project, "trials")
    sponsor_table = _datatable(project, "sponsors")
    sponsorship_table = _datatable(project, "trial_sponsors")
    trial_mapping = _mapping(
        project,
        trial_table,
        entity_type="clinical_trial",
        identity_columns=["nct_id"],
        name_column="brief_title",
        identity_resolution={
            "identifier_claims": [
                {"namespace": "nct_id", "column": "nct_id", "role": "entity_unique"}
            ]
        },
    )
    sponsor_mapping = _mapping(
        project,
        sponsor_table,
        entity_type="organization",
        identity_columns=["sponsor_ror"],
        name_column="sponsor_name",
        identity_resolution={
            "identifier_claims": [
                {"namespace": "ror_id", "column": "sponsor_ror", "role": "entity_unique"}
            ]
        },
    )
    sponsorship_mapping = _mapping(
        project,
        sponsorship_table,
        entity_type="clinical_trial_sponsor",
        identity_columns=["nct_id", "sponsor_ror"],
        name_column="sponsor_name",
        identity_resolution={},
        relationship_mappings=[
            {
                "relationship_type": "trial_sponsor_trial",
                "source_columns": ["nct_id"],
                "target_mapping_id": str(trial_mapping.id),
                "target_entity_type": "clinical_trial",
                "target_identity_columns": ["nct_id"],
            },
            {
                "relationship_type": "trial_sponsor_organization",
                "source_columns": ["sponsor_ror"],
                "target_mapping_id": str(sponsor_mapping.id),
                "target_entity_type": "organization",
                "target_identity_columns": ["sponsor_ror"],
            },
        ],
    )
    session.add_all(
        [
            trial_table,
            sponsor_table,
            sponsorship_table,
            trial_mapping,
            sponsor_mapping,
            sponsorship_mapping,
        ]
    )
    session.commit()
    return sponsorship_mapping


def _datatable(project: Project, name: str) -> DataTable:
    return DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "id", "type": "TEXT"}],
        row_count=1,
        source_filename=f"{name}.csv",
    )


def _mapping(
    project: Project,
    datatable: DataTable,
    *,
    entity_type: str,
    identity_columns: list[str],
    name_column: str,
    identity_resolution: dict,
    relationship_mappings: list[dict] | None = None,
) -> TabularOntologyMapping:
    return TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=datatable.id,
        version=1,
        status="active",
        name=f"{entity_type} mapping",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": entity_type,
            "identity_columns": identity_columns,
            "name_column": name_column,
            "property_mappings": [],
            "relationship_mappings": relationship_mappings or [],
            "aggregation": "row_per_entity",
            "identity_resolution": identity_resolution,
        },
    )


def _run(
    project: Project,
    mapping: TabularOntologyMapping,
) -> TabularOntologyMaterializationRun:
    return TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=mapping.datatable_id,
        mapping_id=mapping.id,
        schema_fingerprint="test-schema",
        status="completed",
    )
