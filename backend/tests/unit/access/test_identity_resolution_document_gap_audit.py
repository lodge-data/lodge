from __future__ import annotations

from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind


def test_accuracy_audit_warns_on_document_duplicate_names_missing_unique_claims(
    db_session: Session,
    project: Project,
) -> None:
    contract = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="institution",
        version=1,
        enabled=True,
        strategy="deterministic_only",
        identifier_role_config={
            "namespaces": [{"namespace": "ror_id", "role": "entity_unique"}],
        },
    )
    db_session.add(contract)
    documents = [
        Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title=f"Document {index}",
            source_path=f"source:openalex_works:W{index}.txt",
        )
        for index in (1, 2, 3)
    ]
    db_session.add_all(documents)
    db_session.flush()
    db_session.add_all(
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
        for name, document in zip(
            (
                "University of Chicago",
                "  university   of chicago  ",
                "Westlake University",
            ),
            documents,
            strict=True,
        )
    )
    db_session.commit()

    payload = ir.collect_identity_resolution_accuracy_audit(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_names=["institution"],
        sample_size=5,
    )

    row = payload["entity_types"][0]
    assert row["missing_entity_unique_claim_breakdown"] == {
        "missing_entities": 3,
        "source_mapping_entities": 0,
        "scoped_unresolved_target_entities": 0,
        "source_mapping_composite_key_entities": 0,
        "source_mapping_unexplained_entities": 0,
        "document_entities": 3,
        "document_duplicate_name_blocks": 1,
        "document_duplicate_name_entities": 2,
        "semantic_or_unscoped_entities": 0,
    }
    assert {
        "reason": "missing_entity_unique_claims",
        "count": 3,
        "warning_count": 2,
        "breakdown": row["missing_entity_unique_claim_breakdown"],
    } in row["why_not_merged"]
    assert payload["gate_status"] == "pass"
    warning = next(finding for finding in payload["findings"] if finding["severity"] == "warning")
    assert warning["code"] == "identity_entity_unique_claim_gap"
    assert warning["count"] == 2
    assert warning["observed_count"] == 3
    assert [sample["document_duplicate_name"] for sample in warning["samples"]] == [
        True,
        True,
        False,
    ]
    assert warning["document_context_identifier_claims"] == {
        "specs": 0,
        "specs_evaluated": 0,
        "specs_truncated": False,
        "by_entity_type": [],
        "by_spec": [],
    }
    assert warning["document_authority_enrichment"]["total_missing_document_entities"] == 3
    assert warning["document_authority_enrichment"]["group_count"] == 2
    assert warning["document_authority_enrichment"]["groups"][0]["normalized_name"] == (
        "university of chicago"
    )
    assert warning["document_authority_enrichment"]["groups"][0]["work_context_ids"] == []
    info = next(
        finding
        for finding in payload["findings"]
        if finding["severity"] == "info" and finding["code"] == "identity_entity_unique_claim_gap"
    )
    assert info["count"] == 1
