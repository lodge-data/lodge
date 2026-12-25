import uuid

from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind


def test_backfills_document_author_claim_from_unique_source_fact_context(
    db_session: Session,
    project: Project,
) -> None:
    authorship_mapping, _author_mapping, _publication_mapping = _openalex_authorship_mappings(
        db_session,
        project,
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Compiler notes",
        source_path="source:openalex_works:W123.txt",
    )
    author = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Lovelace",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    run = _run(project, authorship_mapping)
    db_session.add_all([document, author, run])
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=authorship_mapping.datatable_id,
            mapping_id=authorship_mapping.id,
            materialization_run_id=run.id,
            entity_id=None,
            row_key="authorship-1",
            identity_values={"work_id": "W123", "author_id": "A456"},
            source_columns={"author_name": "Ada Lovelace"},
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=authorship_mapping.datatable_id,
        )
    )
    db_session.commit()

    diagnostics = ir.document_context_identifier_claim_diagnostics_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
    )
    inserted = ir.backfill_document_context_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
    )

    assert diagnostics["specs"] == 1
    assert diagnostics["specs_evaluated"] == 1
    assert diagnostics["specs_truncated"] is False
    author_diagnostics = diagnostics["by_entity_type"][0]
    assert author_diagnostics["eligible_specs"] == 1
    assert author_diagnostics["ineligible_specs"] == 0
    assert author_diagnostics["document_entities_with_work_context"] == 1
    assert author_diagnostics["source_fact_rows"] == 1
    assert author_diagnostics["candidate_rows_with_id_and_name"] == 1
    assert author_diagnostics["unique_context_matches"] == 1
    assert author_diagnostics["ambiguous_context_matches"] == 0
    assert author_diagnostics["missing_context_matches"] == 0
    assert diagnostics["by_spec"][0]["eligible_for_backfill"] is True
    assert diagnostics["by_spec"][0]["ineligible_reason"] is None
    claims = db_session.exec(
        select(EntityIdentifierClaim).where(col(EntityIdentifierClaim.entity_id) == author.id)
    ).all()
    assert inserted == 1
    assert [(claim.namespace_name, claim.normalized_value) for claim in claims] == [
        ("openalex_author_id", "A456")
    ]
    assert claims[0].metadata_json["source"] == "document_context.source_fact_identity"


def test_skips_document_context_claim_when_context_name_is_ambiguous(
    db_session: Session,
    project: Project,
) -> None:
    authorship_mapping, _author_mapping, _publication_mapping = _openalex_authorship_mappings(
        db_session,
        project,
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Compiler notes",
        source_path="source:openalex_works:W123.txt",
    )
    author = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Lovelace",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    run = _run(project, authorship_mapping)
    db_session.add_all([document, author, run])
    db_session.flush()
    for index, author_id in enumerate(("A456", "A789")):
        db_session.add(
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=authorship_mapping.datatable_id,
                mapping_id=authorship_mapping.id,
                materialization_run_id=run.id,
                entity_id=None,
                row_key=f"authorship-{index}",
                identity_values={"work_id": "W123", "author_id": author_id},
                source_columns={"author_name": "Ada Lovelace"},
                source_asset_kind=AssetKind.DATATABLE.value,
                source_asset_id=authorship_mapping.datatable_id,
            )
    )
    db_session.commit()

    diagnostics = ir.document_context_identifier_claim_diagnostics_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
    )
    inserted = ir.backfill_document_context_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
    )

    assert inserted == 0
    author_diagnostics = diagnostics["by_entity_type"][0]
    assert author_diagnostics["source_fact_rows"] == 2
    assert author_diagnostics["candidate_rows_with_id_and_name"] == 2
    assert author_diagnostics["unique_context_matches"] == 0
    assert author_diagnostics["ambiguous_context_matches"] == 1
    assert author_diagnostics["missing_context_matches"] == 0


def test_document_context_diagnostics_marks_specs_without_context_source_rows_ineligible(
    db_session: Session,
    project: Project,
) -> None:
    authorship_mapping, _author_mapping, _publication_mapping = _openalex_authorship_mappings(
        db_session,
        project,
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Compiler notes",
        source_path="source:openalex_works:W123.txt",
    )
    author = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Lovelace",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    run = _run(project, authorship_mapping)
    db_session.add_all([document, author, run])
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=authorship_mapping.datatable_id,
            mapping_id=authorship_mapping.id,
            materialization_run_id=run.id,
            entity_id=None,
            row_key="authorship-1",
            identity_values={"work_id": "W999", "author_id": "A456"},
            source_columns={"author_name": "Ada Lovelace"},
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=authorship_mapping.datatable_id,
        )
    )
    db_session.commit()

    diagnostics = ir.document_context_identifier_claim_diagnostics_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
    )
    inserted = ir.backfill_document_context_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
    )

    assert inserted == 0
    author_diagnostics = diagnostics["by_entity_type"][0]
    assert author_diagnostics["eligible_specs"] == 0
    assert author_diagnostics["ineligible_specs"] == 1
    assert author_diagnostics["source_fact_rows"] == 0
    assert diagnostics["by_spec"][0]["eligible_for_backfill"] is False
    assert (
        diagnostics["by_spec"][0]["ineligible_reason"]
        == "no_source_rows_for_document_work_context"
    )


def test_document_context_diagnostics_counts_rows_missing_safe_identifier(
    db_session: Session,
    project: Project,
) -> None:
    authorship_mapping, _author_mapping, _publication_mapping = _openalex_authorship_mappings(
        db_session,
        project,
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Compiler notes",
        source_path="source:openalex_works:W123.txt",
    )
    author = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Lovelace",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    run = _run(project, authorship_mapping)
    db_session.add_all([document, author, run])
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=authorship_mapping.datatable_id,
            mapping_id=authorship_mapping.id,
            materialization_run_id=run.id,
            entity_id=None,
            row_key="authorship-1",
            identity_values={"work_id": "W123", "author_id": ""},
            source_columns={"author_name": "Ada Lovelace"},
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=authorship_mapping.datatable_id,
        )
    )
    db_session.commit()

    diagnostics = ir.document_context_identifier_claim_diagnostics_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
    )
    inserted = ir.backfill_document_context_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
    )

    assert inserted == 0
    author_diagnostics = diagnostics["by_entity_type"][0]
    assert author_diagnostics["source_fact_rows"] == 1
    assert author_diagnostics["rows_with_target_id"] == 0
    assert author_diagnostics["rows_with_target_name"] == 1
    assert author_diagnostics["candidate_rows_with_id_and_name"] == 0
    assert author_diagnostics["unique_context_matches"] == 0
    assert author_diagnostics["missing_context_matches"] == 1


def test_backfills_document_claim_from_source_column_identifier(
    db_session: Session,
    project: Project,
) -> None:
    authorship_mapping, _author_mapping, _publication_mapping = _openalex_authorship_mappings(
        db_session,
        project,
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Compiler notes",
        source_path="source:openalex_works:W123.txt",
    )
    author = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Lovelace",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    run = _run(project, authorship_mapping)
    db_session.add_all([document, author, run])
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=authorship_mapping.datatable_id,
            mapping_id=authorship_mapping.id,
            materialization_run_id=run.id,
            entity_id=None,
            row_key="authorship-1",
            identity_values={"work_id": "W123"},
            source_columns={"author_id": "A456", "author_name": "Ada Lovelace"},
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=authorship_mapping.datatable_id,
        )
    )
    db_session.commit()

    inserted = ir.backfill_document_context_identifier_claims_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
    )

    claims = db_session.exec(
        select(EntityIdentifierClaim).where(col(EntityIdentifierClaim.entity_id) == author.id)
    ).all()
    assert inserted == 1
    assert [(claim.namespace_name, claim.normalized_value) for claim in claims] == [
        ("openalex_author_id", "A456")
    ]


def _openalex_authorship_mappings(
    session: Session,
    project: Project,
) -> tuple[TabularOntologyMapping, TabularOntologyMapping, TabularOntologyMapping]:
    author_table = _datatable(project, "authors")
    publication_table = _datatable(project, "works")
    authorship_table = _datatable(project, "authorships")
    author_mapping = _mapping(
        project,
        author_table,
        entity_type="author",
        identity_columns=["author_id"],
        name_column="display_name",
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "openalex_author_id",
                    "column": "author_id",
                    "role": "entity_unique",
                }
            ]
        },
    )
    publication_mapping = _mapping(
        project,
        publication_table,
        entity_type="publication",
        identity_columns=["work_id"],
        name_column="title",
        identity_resolution={
            "identifier_claims": [
                {
                    "namespace": "openalex_work_id",
                    "column": "work_id",
                    "role": "entity_unique",
                }
            ]
        },
    )
    authorship_mapping = _mapping(
        project,
        authorship_table,
        entity_type="authorship",
        identity_columns=["work_id", "author_id"],
        name_column="author_name",
        identity_resolution={},
        relationship_mappings=[
            {
                "relationship_type": "authorship_author",
                "source_columns": ["author_id"],
                "target_mapping_id": str(author_mapping.id),
                "target_entity_type": "author",
                "target_identity_columns": ["author_id"],
            },
            {
                "relationship_type": "authorship_publication",
                "source_columns": ["work_id"],
                "target_mapping_id": str(publication_mapping.id),
                "target_entity_type": "publication",
                "target_identity_columns": ["work_id"],
            },
        ],
    )
    session.add_all(
        [
            author_table,
            publication_table,
            authorship_table,
            author_mapping,
            publication_mapping,
            authorship_mapping,
        ]
    )
    session.commit()
    return authorship_mapping, author_mapping, publication_mapping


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
