from __future__ import annotations

from sqlmodel import Session, col, select

import backend.modules.ontology.identity_resolution as ir
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.assets import AssetKind
from backend.tests.unit.ontology.test_document_context_identifier_claims import (
    _openalex_authorship_mappings,
    _run,
)


def test_document_context_diagnostics_samples_same_work_name_mismatches(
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
        canonical_name="Ada L.",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    run = _run(project, authorship_mapping)
    db_session.add_all([document, author, run])
    db_session.flush()
    contribution = EntityTabularContribution(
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
    db_session.add(contribution)
    db_session.commit()

    diagnostics = ir.document_context_identifier_claim_diagnostics_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
    )

    author_diagnostics = diagnostics["by_entity_type"][0]
    assert author_diagnostics["candidate_rows_with_id_and_name"] == 1
    assert author_diagnostics["unique_context_matches"] == 0
    assert author_diagnostics["missing_context_matches"] == 1
    assert author_diagnostics["missing_contexts_with_work_candidates"] == 1
    assert author_diagnostics["missing_contexts_without_work_candidates"] == 0
    assert diagnostics["by_spec"][0]["missing_contexts_with_work_candidates"] == 1
    assert diagnostics["by_spec"][0]["missing_contexts_without_work_candidates"] == 0
    assert diagnostics["by_spec"][0]["candidate_name_mismatch_samples"] == [
        {
            "entity_id": str(author.id),
            "canonical_name": "Ada L.",
            "normalized_name": "ada l.",
            "work_id": "W123",
            "document_id": str(document.id),
            "document_title": None,
            "candidate_count_for_work": 1,
            "candidate_samples": [
                {
                    "matched_name": "Ada Lovelace",
                    "normalized_name": "ada lovelace",
                    "namespace": "openalex_author_id",
                    "raw_value": "A456",
                    "normalized_value": "A456",
                    "validation_status": "valid",
                    "work_id": "W123",
                    "fact_contribution_id": str(contribution.id),
                    "fact_row_key": "authorship-1",
                }
            ],
        }
    ]


def test_document_context_backfill_matches_unicode_hyphen_name_variants(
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
        title="Hyphen notes",
        source_path="source:openalex_works:W123.txt",
    )
    author = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="John-Michael Garrick",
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
            source_columns={"author_name": "John\u2010Michael Garrick"},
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
