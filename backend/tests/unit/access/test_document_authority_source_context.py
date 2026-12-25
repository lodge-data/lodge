from __future__ import annotations

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.assets import AssetKind
from backend.tests.unit.ontology.test_document_context_identifier_claims import (
    _openalex_authorship_mappings,
    _run,
)


def test_document_authority_groups_report_missing_source_context_spec(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(project, work_id="W123")
    db_session.add(document)
    db_session.flush()
    db_session.add(_document_entity(project, document, "organization", "Novo Nordisk"))
    db_session.commit()

    payload = ir.document_authority_enrichment_needs_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="organization",
        namespaces=["ror_id"],
        max_groups=5,
    )

    assert payload["groups"][0]["source_context_status"] == {
        "code": "no_source_context_spec",
        "specs": 0,
        "eligible_specs": 0,
        "ineligible_specs": 0,
        "work_context_ids": [],
        "source_fact_rows": 0,
        "rows_with_target_id": 0,
        "rows_with_target_name": 0,
        "candidate_rows_with_id_and_name": 0,
        "matching_source_values": 0,
        "invalid_identifier_matches": 0,
        "candidate_samples": [],
        "spec_health_samples": [],
        "other_source_context": {
            "rows": 0,
            "rows_by_mapping_status": {},
            "rows_by_entity_type": {},
            "active_non_spec_mapping_ids": [],
            "inactive_mapping_ids_with_active_replacement": [],
            "inactive_mapping_ids_without_active_replacement": [],
            "mappings": [],
        },
    }
    assert payload["source_context_summary"] == {
        "status_counts": {"no_source_context_spec": 1},
        "groups_with_other_source_context": 0,
        "entities_with_other_source_context": 0,
        "no_source_fact_groups_without_other_context": 0,
        "no_source_fact_entities_without_other_context": 0,
        "other_source_context_rows": 0,
        "other_source_context_rows_by_mapping_status": {},
        "other_source_context_rows_by_entity_type": {},
        "source_context_repair_plan": {
            "active_non_spec_rows": 0,
            "inactive_rows_with_active_replacement": 0,
            "inactive_rows_without_active_replacement": 0,
            "groups_with_inactive_rows_without_active_replacement": 0,
            "entities_with_inactive_rows_without_active_replacement": 0,
            "active_non_spec_mapping_ids": [],
            "inactive_mapping_ids_with_active_replacement": [],
            "inactive_mapping_ids_without_active_replacement": [],
            "top_mappings": [],
        },
    }


def test_document_authority_groups_report_source_fact_row_statuses(
    db_session: Session,
    project: Project,
) -> None:
    authorship_mapping, _author_mapping, _publication_mapping = _openalex_authorship_mappings(
        db_session,
        project,
    )
    exact_document = _document(project, work_id="W123")
    mismatch_document = _document(project, work_id="W456")
    absent_document = _document(project, work_id="W789")
    run = _run(project, authorship_mapping)
    db_session.add_all([exact_document, mismatch_document, absent_document, run])
    db_session.flush()
    other_mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=authorship_mapping.datatable_id,
        version=2,
        status="superseded",
        name="Publication-only work rows",
        schema_fingerprint="test-schema",
        mapping_config={
            "entity_type": "publication_note",
            "identity_columns": ["work_id"],
            "identity_resolution": {},
        },
    )
    db_session.add(other_mapping)
    db_session.flush()
    exact_contribution = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=authorship_mapping.datatable_id,
        mapping_id=authorship_mapping.id,
        materialization_run_id=run.id,
        entity_id=None,
        row_key="authorship-1",
        identity_values={"work_id": "W123", "author_id": "A123"},
        source_columns={"author_name": "Ada Lovelace"},
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=authorship_mapping.datatable_id,
    )
    mismatch_contribution = EntityTabularContribution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=authorship_mapping.datatable_id,
        mapping_id=authorship_mapping.id,
        materialization_run_id=run.id,
        entity_id=None,
        row_key="authorship-2",
        identity_values={"work_id": "W456", "author_id": "A456"},
        source_columns={"author_name": "Different Person"},
        source_asset_kind=AssetKind.DATATABLE.value,
        source_asset_id=authorship_mapping.datatable_id,
    )
    db_session.add_all(
        [
            _document_entity(project, exact_document, "author", "Ada Lovelace"),
            _document_entity(project, mismatch_document, "author", "Grace Hopper"),
            _document_entity(project, absent_document, "author", "Katherine Johnson"),
            exact_contribution,
            mismatch_contribution,
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=authorship_mapping.datatable_id,
                mapping_id=other_mapping.id,
                materialization_run_id=run.id,
                entity_id=None,
                row_key="other-work-row",
                identity_values={"work_id": "W789"},
                source_columns={},
                source_asset_kind=AssetKind.DATATABLE.value,
                source_asset_id=authorship_mapping.datatable_id,
            ),
        ]
    )
    db_session.commit()

    payload = ir.document_authority_enrichment_needs_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
        namespaces=["openalex_author_id"],
        max_groups=5,
    )

    statuses = {
        group["normalized_name"]: group["source_context_status"]
        for group in payload["groups"]
    }
    assert statuses["ada lovelace"]["code"] == "unique_source_context_match"
    assert statuses["ada lovelace"]["matching_source_values"] == 1
    assert statuses["grace hopper"]["code"] == "source_name_mismatch"
    assert statuses["grace hopper"]["candidate_samples"] == [
        {
            "matched_name": "Different Person",
            "normalized_name": "different person",
            "namespace": "openalex_author_id",
            "raw_value": "A456",
            "normalized_value": "A456",
            "validation_status": "valid",
            "work_id": "W456",
            "fact_mapping_id": str(authorship_mapping.id),
            "fact_contribution_id": str(mismatch_contribution.id),
            "fact_row_key": "authorship-2",
        }
    ]
    assert statuses["grace hopper"]["spec_health_samples"] == [
        {
            "fact_mapping_id": str(authorship_mapping.id),
            "context_entity_type": "publication",
            "context_namespace_name": "openalex_work_id",
            "context_column": "work_id",
            "target_entity_type": "author",
            "target_namespace_name": "openalex_author_id",
            "work_column": "work_id",
            "target_id_column": "author_id",
            "target_name_column": "author_name",
            "source_fact_rows": 1,
            "rows_with_target_id": 1,
            "rows_with_target_name": 1,
            "candidate_rows_with_id_and_name": 1,
            "eligible": True,
            "status": "source_rows_have_candidate_identity",
        }
    ]
    assert statuses["katherine johnson"]["code"] == "no_source_fact_rows"
    assert statuses["katherine johnson"]["source_fact_rows"] == 0
    assert statuses["katherine johnson"]["other_source_context"] == {
        "rows": 1,
        "rows_by_mapping_status": {"superseded": 1},
        "rows_by_entity_type": {"publication_note": 1},
        "active_non_spec_mapping_ids": [],
        "inactive_mapping_ids_with_active_replacement": [],
        "inactive_mapping_ids_without_active_replacement": [str(other_mapping.id)],
        "mappings": [
            {
                "mapping_id": str(other_mapping.id),
                "mapping_name": "Publication-only work rows",
                "mapping_status": "superseded",
                "datatable_id": str(authorship_mapping.datatable_id),
                "entity_type": "publication_note",
                "active_replacement_mapping_ids": [],
                "rows": 1,
                "work_columns": ["work_id"],
            }
        ],
    }
    assert payload["source_context_summary"] == {
        "status_counts": {
            "no_source_fact_rows": 1,
            "source_name_mismatch": 1,
            "unique_source_context_match": 1,
        },
        "groups_with_other_source_context": 1,
        "entities_with_other_source_context": 1,
        "no_source_fact_groups_without_other_context": 0,
        "no_source_fact_entities_without_other_context": 0,
        "other_source_context_rows": 1,
        "other_source_context_rows_by_mapping_status": {"superseded": 1},
        "other_source_context_rows_by_entity_type": {"publication_note": 1},
        "source_context_repair_plan": {
            "active_non_spec_rows": 0,
            "inactive_rows_with_active_replacement": 0,
            "inactive_rows_without_active_replacement": 1,
            "groups_with_inactive_rows_without_active_replacement": 1,
            "entities_with_inactive_rows_without_active_replacement": 1,
            "active_non_spec_mapping_ids": [],
            "inactive_mapping_ids_with_active_replacement": [],
            "inactive_mapping_ids_without_active_replacement": [str(other_mapping.id)],
            "top_mappings": [
                {
                    "mapping_id": str(other_mapping.id),
                    "mapping_name": "Publication-only work rows",
                    "mapping_status": "superseded",
                    "datatable_id": str(authorship_mapping.datatable_id),
                    "entity_type": "publication_note",
                    "rows": 1,
                    "active_replacement_mapping_ids": [],
                    "recommended_action": "approve_or_reactivate_source_mapping",
                }
            ],
        },
    }
    assert statuses["katherine johnson"]["spec_health_samples"] == [
        {
            "fact_mapping_id": str(authorship_mapping.id),
            "context_entity_type": "publication",
            "context_namespace_name": "openalex_work_id",
            "context_column": "work_id",
            "target_entity_type": "author",
            "target_namespace_name": "openalex_author_id",
            "work_column": "work_id",
            "target_id_column": "author_id",
            "target_name_column": "author_name",
            "source_fact_rows": 0,
            "rows_with_target_id": 0,
            "rows_with_target_name": 0,
            "candidate_rows_with_id_and_name": 0,
            "eligible": False,
            "status": "no_source_fact_rows_for_work_context",
        }
    ]


def _document(project: Project, *, work_id: str) -> Document:
    return Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=f"Work {work_id}",
        source_path=f"source:openalex_works:{work_id}.txt",
    )


def _document_entity(
    project: Project,
    document: Document,
    entity_type: str,
    name: str,
) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
