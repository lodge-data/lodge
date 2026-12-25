from __future__ import annotations

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.document_authority.actions import (
    document_authority_action_summary,
)


def test_document_authority_action_summary_marks_person_like_policy_blocks(
    db_session: Session,
    project: Project,
) -> None:
    namespace = next(
        namespace
        for namespace in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
        if namespace.name == "openalex_author_id"
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Author note",
        source_path="source:openalex_works:W123.txt",
    )
    authority = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Lovelace",
        aliases=[],
        properties={},
    )
    missing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Lovelace",
        aliases=[],
        properties={},
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    db_session.add_all([document, authority, missing])
    db_session.flush()
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=authority.id,
            entity_type_name="author",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="https://openalex.org/A123",
            normalized_value="A123",
            validation_status="valid",
        )
    )
    db_session.commit()

    payload = ir.document_authority_enrichment_needs_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="author",
        namespaces=["openalex_author_id"],
    )

    assert payload["action_summary"] == {
        "total_missing_document_entities": 1,
        "accounted_document_entities": 1,
        "unaccounted_document_entities": 0,
        "automatic_claim_copy_entities": 0,
        "source_context_repair_entities": 0,
        "manual_or_external_resolution_entities": 1,
        "person_like_policy_blocked_entities": 1,
        "primary_action": "blocked_by_resolution_policy",
        "actions": [
            {
                "action": "blocked_by_resolution_policy",
                "entities": 1,
                "groups": 1,
                "automatic": False,
                "reason": "person_like_entity_type",
            }
        ],
    }


def test_document_authority_action_summary_counts_auto_ambiguous_and_external_work(
    db_session: Session,
    project: Project,
) -> None:
    namespace = next(
        namespace
        for namespace in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
        if namespace.name == "ror_id"
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Institution note",
        source_path="source:openalex_works:W123.txt",
    )
    db_session.add(document)
    db_session.flush()
    auto_authority = _institution(project, "Repairable Lab")
    ambiguous_authorities = [
        _institution(project, "Ambiguous Lab"),
        _institution(project, "Ambiguous Lab"),
    ]
    missing = [
        _document_institution(project, document.id, "Repairable Lab"),
        _document_institution(project, document.id, "Ambiguous Lab"),
        _document_institution(project, document.id, "Absent Lab"),
    ]
    db_session.add_all([auto_authority, *ambiguous_authorities, *missing])
    db_session.flush()
    for index, authority in enumerate([auto_authority, *ambiguous_authorities], start=1):
        db_session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=authority.id,
                entity_type_name="institution",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value=f"https://ror.org/test{index}",
                normalized_value=f"test{index}",
                validation_status="valid",
            )
        )
    db_session.commit()

    payload = ir.document_authority_enrichment_needs_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="institution",
        namespaces=["ror_id"],
    )

    assert payload["action_summary"] == {
        "total_missing_document_entities": 3,
        "accounted_document_entities": 3,
        "unaccounted_document_entities": 0,
        "automatic_claim_copy_entities": 1,
        "source_context_repair_entities": 0,
        "manual_or_external_resolution_entities": 2,
        "person_like_policy_blocked_entities": 0,
        "primary_action": "enrich_external_authority_claims",
        "actions": [
            {
                "action": "backfill_local_authority_claims",
                "entities": 1,
                "groups": 1,
                "automatic": True,
                "reason": "single_non_person_local_authority_candidate",
            },
            {
                "action": "resolve_ambiguous_local_authority",
                "entities": 1,
                "groups": 1,
                "automatic": False,
                "reason": "multiple_same_name_local_authority_candidates",
            },
            {
                "action": "enrich_external_authority_claims",
                "entities": 1,
                "groups": 1,
                "automatic": False,
                "reason": "no_same_name_local_authority_candidate",
            },
        ],
    }


def test_document_authority_action_summary_prefers_source_context_repair() -> None:
    payload = document_authority_action_summary(
        readiness={
            "policy_eligible_single_candidate_entities": 0,
            "policy_eligible_single_candidate_groups": 0,
            "policy_blocked_single_candidate_entities": 0,
            "policy_blocked_single_candidate_groups": 0,
            "ambiguous_local_authority_candidate_entities": 0,
            "ambiguous_local_authority_candidate_groups": 0,
            "entities_without_local_authority_candidates": 7,
            "groups_without_local_authority_candidates": 4,
        },
        total_missing_document_entities=7,
        source_context_summary={
            "entities_with_other_source_context": 5,
            "groups_with_other_source_context": 3,
        },
    )

    assert payload == {
        "total_missing_document_entities": 7,
        "accounted_document_entities": 7,
        "unaccounted_document_entities": 0,
        "automatic_claim_copy_entities": 0,
        "source_context_repair_entities": 5,
        "manual_or_external_resolution_entities": 7,
        "person_like_policy_blocked_entities": 0,
        "primary_action": "repair_source_context_projection",
        "actions": [
            {
                "action": "repair_source_context_projection",
                "entities": 5,
                "groups": 3,
                "automatic": False,
                "reason": "inactive_or_non_spec_source_context_rows",
            },
            {
                "action": "enrich_external_authority_claims",
                "entities": 2,
                "groups": 1,
                "automatic": False,
                "reason": "no_same_name_local_authority_candidate",
            },
        ],
    }


def _institution(project: Project, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name=name,
        aliases=[],
        properties={},
    )


def _document_institution(
    project: Project,
    document_id,
    name: str,
) -> Entity:
    entity = _institution(project, name)
    entity.source_asset_kind = AssetKind.DOCUMENT.value
    entity.source_asset_id = document_id
    return entity
