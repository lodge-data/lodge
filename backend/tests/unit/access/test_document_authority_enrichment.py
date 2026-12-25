from __future__ import annotations

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.tests.unit.ontology.test_document_context_identifier_claims import _openalex_authorship_mappings


def test_document_authority_enrichment_groups_missing_document_identifier_needs(
    db_session: Session,
    project: Project,
) -> None:
    _openalex_authorship_mappings(db_session, project)
    first_document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Compiler notes",
        source_path="source:openalex_works:W123.txt",
    )
    second_document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="More compiler notes",
        source_path="source:openalex_works:W456.txt",
    )
    db_session.add_all([first_document, second_document])
    db_session.flush()
    namespace = next(
        namespace
        for namespace in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
        if namespace.name == "openalex_author_id"
    )
    authority = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="author",
        canonical_name="Ada Lovelace",
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add(authority)
    db_session.flush()
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=authority.id,
            entity_type_name="author",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="https://openalex.org/A456",
            normalized_value="A456",
            validation_status="valid",
        )
    )
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="author",
                canonical_name="Ada Lovelace",
                aliases=[],
                properties={},
                mention_count=1,
                source_asset_kind=AssetKind.DOCUMENT.value,
                source_asset_id=first_document.id,
            ),
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="author",
                canonical_name="  ada   lovelace ",
                aliases=[],
                properties={},
                mention_count=1,
                source_asset_kind=AssetKind.DOCUMENT.value,
                source_asset_id=second_document.id,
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
        max_contexts_per_group=1,
    )

    assert payload["target_entity_type"] == "author"
    assert payload["requested_namespaces"] == ["openalex_author_id"]
    assert payload["total_missing_document_entities"] == 2
    assert payload["sampled_document_entities"] == 2
    assert payload["source_rows_truncated"] is False
    assert payload["group_count"] == 1
    assert payload["groups_truncated"] is False
    assert payload["local_authority_readiness"] == {
        "person_like_entity_type": True,
        "groups_without_local_authority_candidates": 0,
        "entities_without_local_authority_candidates": 0,
        "groups_with_local_authority_candidates": 1,
        "entities_with_local_authority_candidates": 2,
        "single_local_authority_candidate_groups": 1,
        "single_local_authority_candidate_entities": 2,
        "ambiguous_local_authority_candidate_groups": 0,
        "ambiguous_local_authority_candidate_entities": 0,
        "policy_eligible_single_candidate_groups": 0,
        "policy_eligible_single_candidate_entities": 0,
        "policy_blocked_single_candidate_groups": 1,
        "policy_blocked_single_candidate_entities": 2,
        "policy_blocked_reason": "person_like_entity_type",
    }
    group = payload["groups"][0]
    assert group["normalized_name"] == "ada lovelace"
    assert group["sample_entity_count"] == 2
    assert group["work_context_namespace"] == "openalex_work_id"
    assert group["work_context_ids"] == ["W123", "W456"]
    assert len(group["sample_contexts"]) == 1
    assert group["sample_contexts"][0]["work_context_ids"] in (["W123"], ["W456"])
    assert group["local_authority_candidate_count"] == 1
    assert group["local_authority_candidates_truncated"] is False
    assert group["local_authority_candidates"] == [
        {
            "entity_id": str(authority.id),
            "canonical_name": "Ada Lovelace",
            "identifier_claims": [
                {"namespace": "openalex_author_id", "normalized_value": "A456"}
            ],
        }
    ]


def test_document_authority_enrichment_marks_non_person_single_candidates_policy_eligible(
    db_session: Session,
    project: Project,
) -> None:
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Institution notes",
        source_path="source:openalex_works:W123.txt",
    )
    db_session.add(document)
    db_session.flush()
    namespace = next(
        namespace
        for namespace in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
        if namespace.name == "ror_id"
    )
    authority = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="University of Chicago",
        aliases=[],
        properties={},
        mention_count=1,
    )
    missing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="University of Chicago",
        aliases=[],
        properties={},
        mention_count=1,
        source_asset_kind=AssetKind.DOCUMENT.value,
        source_asset_id=document.id,
    )
    db_session.add_all([authority, missing])
    db_session.flush()
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=authority.id,
            entity_type_name="institution",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="https://ror.org/024mw5h28",
            normalized_value="024mw5h28",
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
        max_groups=5,
    )

    assert payload["local_authority_readiness"] == {
        "person_like_entity_type": False,
        "groups_without_local_authority_candidates": 0,
        "entities_without_local_authority_candidates": 0,
        "groups_with_local_authority_candidates": 1,
        "entities_with_local_authority_candidates": 1,
        "single_local_authority_candidate_groups": 1,
        "single_local_authority_candidate_entities": 1,
        "ambiguous_local_authority_candidate_groups": 0,
        "ambiguous_local_authority_candidate_entities": 0,
        "policy_eligible_single_candidate_groups": 1,
        "policy_eligible_single_candidate_entities": 1,
        "policy_blocked_single_candidate_groups": 0,
        "policy_blocked_single_candidate_entities": 0,
        "policy_blocked_reason": None,
    }


def test_document_authority_enrichment_classifies_absent_and_ambiguous_authority(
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
        title="Institution notes",
        source_path="source:openalex_works:W123.txt",
    )
    db_session.add(document)
    db_session.flush()
    authorities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="institution",
            canonical_name="Ambiguous Lab",
            aliases=[],
            properties={},
            mention_count=1,
        )
        for _ in range(2)
    ]
    missing = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="institution",
            canonical_name=name,
            aliases=[],
            properties={},
            mention_count=1,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=document.id,
        )
        for name in ("Ambiguous Lab", "Absent Lab")
    ]
    db_session.add_all([*authorities, *missing])
    db_session.flush()
    for index, authority in enumerate(authorities, start=1):
        db_session.add(
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=authority.id,
                entity_type_name="institution",
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value=f"ror-{index}",
                normalized_value=f"ror-{index}",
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
        max_groups=5,
    )

    assert payload["local_authority_readiness"] == {
        "person_like_entity_type": False,
        "groups_without_local_authority_candidates": 1,
        "entities_without_local_authority_candidates": 1,
        "groups_with_local_authority_candidates": 1,
        "entities_with_local_authority_candidates": 1,
        "single_local_authority_candidate_groups": 0,
        "single_local_authority_candidate_entities": 0,
        "ambiguous_local_authority_candidate_groups": 1,
        "ambiguous_local_authority_candidate_entities": 1,
        "policy_eligible_single_candidate_groups": 0,
        "policy_eligible_single_candidate_entities": 0,
        "policy_blocked_single_candidate_groups": 0,
        "policy_blocked_single_candidate_entities": 0,
        "policy_blocked_reason": None,
    }


def test_document_authority_readiness_counts_full_backlog_when_groups_are_sampled(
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
        title="Institution notes",
        source_path="source:openalex_works:W123.txt",
    )
    authority = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="Repairable Lab",
        aliases=[],
        properties={},
        mention_count=1,
    )
    invalid_authority = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="institution",
        canonical_name="Absent Lab",
        aliases=[],
        properties={},
        mention_count=1,
    )
    db_session.add_all([document, authority, invalid_authority])
    db_session.flush()
    db_session.add_all([
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=authority.id,
            entity_type_name="institution",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="https://ror.org/024mw5h28",
            normalized_value="024mw5h28",
            validation_status="valid",
        ),
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=invalid_authority.id,
            entity_type_name="institution",
            namespace_id=namespace.id,
            namespace_name=namespace.name,
            raw_value="invalid-ror",
            normalized_value="invalid-ror",
            validation_status="invalid",
        ),
    ])
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="institution",
                canonical_name=name,
                aliases=[],
                properties={},
                mention_count=1,
                source_asset_kind=AssetKind.DOCUMENT.value,
                source_asset_id=document.id,
            )
            for name in ("Absent Lab", "Repairable Lab")
        ]
    )
    db_session.commit()

    payload = ir.document_authority_enrichment_needs_for_project(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="institution",
        namespaces=["ror_id"],
        max_groups=1,
    )

    assert payload["group_count"] == 1
    assert payload["groups_truncated"] is True
    assert payload["sampled_local_authority_readiness"][
        "groups_with_local_authority_candidates"
    ] == 0
    assert payload["local_authority_readiness"] == {
        "person_like_entity_type": False,
        "groups_without_local_authority_candidates": 1,
        "entities_without_local_authority_candidates": 1,
        "groups_with_local_authority_candidates": 1,
        "entities_with_local_authority_candidates": 1,
        "single_local_authority_candidate_groups": 1,
        "single_local_authority_candidate_entities": 1,
        "ambiguous_local_authority_candidate_groups": 0,
        "ambiguous_local_authority_candidate_entities": 0,
        "policy_eligible_single_candidate_groups": 1,
        "policy_eligible_single_candidate_entities": 1,
        "policy_blocked_single_candidate_groups": 0,
        "policy_blocked_single_candidate_entities": 0,
        "policy_blocked_reason": None,
    }
