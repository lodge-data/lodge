from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.asset_graph.dispatch.status import execution_dedupe_key
from backend.modules.assets import AssetKind
from backend.modules.ontology.e2e_scale.unstructured import (
    unstructured_scope_failures,
    unstructured_scope_validation,
)
from backend.modules.ontology.identity_resolution.contracts import seed_identity_namespaces
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.source_entities.contributions import (
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)


def test_unstructured_scope_flags_document_hard_identifier_without_linked_claim(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project, title="Identifier evidence")
    contribution, envelope = _document_contribution(
        db_session,
        project,
        document=document,
        contribution_key="doc:property-hard-id",
    )
    entity = project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=document.id,
        projection_envelope=envelope,
    ).entity
    namespace = _seed_contract_and_namespace(db_session, project)
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="institution",
            namespace_id=namespace.id,
            namespace_name="ror_id",
            raw_value="https://ror.org/03yrm5c26",
            normalized_value="03yrm5c26",
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=document.id,
            validation_status="valid",
        )
    )
    _execution(db_session, project, document, status=AssetGraphExecutionStatus.SUCCEEDED)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["document_hard_identifier_claim_coverage"] == {
        "expected_hard_identifier_claims": 1,
        "linked_hard_identifier_claims": 0,
        "entity_level_hard_identifier_claims": 1,
        "missing_linked_hard_identifier_claims": 1,
    }
    assert (
        "document projection has 1 hard identifier value(s) without "
        "contribution-linked claim evidence"
    ) in unstructured_scope_failures(validation)


def test_unstructured_scope_accepts_document_hard_identifier_linked_claim(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project, title="Linked identifier evidence")
    contribution, envelope = _document_contribution(
        db_session,
        project,
        document=document,
        contribution_key="doc:linked-property-hard-id",
    )
    entity = project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=document.id,
        projection_envelope=envelope,
    ).entity
    namespace = _seed_contract_and_namespace(db_session, project)
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="institution",
            namespace_id=namespace.id,
            namespace_name="ror_id",
            raw_value="https://ror.org/03yrm5c26",
            normalized_value="03yrm5c26",
            ontology_entity_contribution_id=contribution.id,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=document.id,
            validation_status="valid",
        )
    )
    _execution(db_session, project, document, status=AssetGraphExecutionStatus.SUCCEEDED)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["document_hard_identifier_claim_coverage"] == {
        "expected_hard_identifier_claims": 1,
        "linked_hard_identifier_claims": 1,
        "entity_level_hard_identifier_claims": 0,
        "missing_linked_hard_identifier_claims": 0,
    }
    assert unstructured_scope_failures(validation) == []


def test_unstructured_scope_rejects_wrong_value_document_hard_identifier_claim(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project, title="Wrong identifier evidence")
    contribution, envelope = _document_contribution(
        db_session,
        project,
        document=document,
        contribution_key="doc:wrong-property-hard-id",
    )
    entity = project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=document.id,
        projection_envelope=envelope,
    ).entity
    namespace = _seed_contract_and_namespace(db_session, project)
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="institution",
            namespace_id=namespace.id,
            namespace_name="ror_id",
            raw_value="https://ror.org/05xpvk416",
            normalized_value="05xpvk416",
            ontology_entity_contribution_id=contribution.id,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=document.id,
            validation_status="valid",
        )
    )
    _execution(db_session, project, document, status=AssetGraphExecutionStatus.SUCCEEDED)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["document_hard_identifier_claim_coverage"] == {
        "expected_hard_identifier_claims": 1,
        "linked_hard_identifier_claims": 0,
        "entity_level_hard_identifier_claims": 0,
        "missing_linked_hard_identifier_claims": 1,
    }
    assert (
        "document projection has 1 hard identifier value(s) without "
        "contribution-linked claim evidence"
    ) in unstructured_scope_failures(validation)


def test_unstructured_scope_accepts_normalized_document_hard_identifier_claim(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project, title="Normalized identifier evidence")
    contribution, envelope = _document_contribution(
        db_session,
        project,
        document=document,
        contribution_key="doc:normalized-property-hard-id",
        entity_properties={"ror_id": "03yrm5c26"},
    )
    entity = project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=document.id,
        projection_envelope=envelope,
    ).entity
    namespace = _seed_contract_and_namespace(db_session, project)
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type_name="institution",
            namespace_id=namespace.id,
            namespace_name="ror_id",
            raw_value="https://ror.org/03yrm5c26",
            normalized_value="03yrm5c26",
            ontology_entity_contribution_id=contribution.id,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=document.id,
            validation_status="valid",
        )
    )
    _execution(db_session, project, document, status=AssetGraphExecutionStatus.SUCCEEDED)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["document_hard_identifier_claim_coverage"] == {
        "expected_hard_identifier_claims": 1,
        "linked_hard_identifier_claims": 1,
        "entity_level_hard_identifier_claims": 0,
        "missing_linked_hard_identifier_claims": 0,
    }
    assert unstructured_scope_failures(validation) == []


def test_unstructured_scope_expects_document_hard_identifier_alias_claims(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project, title="Alias identifier evidence")
    contribution, envelope = _document_contribution(
        db_session,
        project,
        document=document,
        contribution_key="doc:alias-property-hard-id",
        entity_properties={
            "ror": "https://ror.org/03yrm5c26",
            "ror_id": "https://ror.org/03yrm5c26",
        },
    )
    project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=document.id,
        projection_envelope=envelope,
    )
    _seed_contract_and_namespace(db_session, project)
    _execution(db_session, project, document, status=AssetGraphExecutionStatus.SUCCEEDED)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["document_hard_identifier_claim_coverage"] == {
        "expected_hard_identifier_claims": 1,
        "linked_hard_identifier_claims": 0,
        "entity_level_hard_identifier_claims": 0,
        "missing_linked_hard_identifier_claims": 1,
    }
    assert (
        "document projection has 1 hard identifier value(s) without "
        "contribution-linked claim evidence"
    ) in unstructured_scope_failures(validation)


def test_unstructured_scope_applies_wildcard_document_resolution_contracts(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project, title="Wildcard identifier evidence")
    contribution, envelope = _document_contribution(
        db_session,
        project,
        document=document,
        contribution_key="doc:wildcard-hard-id",
    )
    project_source_entity_contribution(
        db_session,
        contribution=contribution,
        source_document_id=document.id,
        projection_envelope=envelope,
    )
    _seed_contract_and_namespace(db_session, project, entity_type_name="*")
    _execution(db_session, project, document, status=AssetGraphExecutionStatus.SUCCEEDED)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["document_hard_identifier_claim_coverage"] == {
        "expected_hard_identifier_claims": 1,
        "linked_hard_identifier_claims": 0,
        "entity_level_hard_identifier_claims": 0,
        "missing_linked_hard_identifier_claims": 1,
    }
    assert (
        "document projection has 1 hard identifier value(s) without "
        "contribution-linked claim evidence"
    ) in unstructured_scope_failures(validation)


def _seed_contract_and_namespace(
    session: Session,
    project: Project,
    *,
    entity_type_name: str = "institution",
):
    namespace = {row.name: row for row in seed_identity_namespaces(session, tenant_id=None)}[
        "ror_id"
    ]
    session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=entity_type_name,
            version=1,
            enabled=True,
            strategy="deterministic_only",
            hard_identifier_namespaces=["ror_id"],
            weak_identifier_namespaces=[],
        )
    )
    return namespace


def _document_contribution(
    session: Session,
    project: Project,
    *,
    document: Document,
    contribution_key: str,
    entity_properties: dict | None = None,
):
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=0,
        content="Verified Institute appears in this page.",
        token_count=6,
    )
    document.chunk_count = 1
    session.add_all([document, chunk])
    session.flush()
    _run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.DOCUMENT,
        source_asset_id=document.id,
        trigger_kind="test",
        projector_id=f"document_entity_projector:{document.id}",
        write_scope=f"document_entity_projector:document:{document.id}",
    )
    contribution = upsert_source_entity_contribution(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        contribution_key=contribution_key,
        extractor_id="document_entity_projector",
        entity_type="institution",
        entity_name="Verified Institute",
        entity_properties=entity_properties or {"ror_id": "https://ror.org/03yrm5c26"},
        evidence_text=chunk.content,
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )
    return contribution, envelope


def _document(session: Session, project: Project, *, title: str) -> Document:
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"/docs/{title.lower().replace(' ', '-')}.txt",
        mime_type="text/plain",
        processing_status="complete",
    )
    session.add(document)
    session.flush()
    return document


def _execution(
    session: Session,
    project: Project,
    document: Document,
    *,
    status: str,
) -> AssetGraphExecution:
    now = datetime.now(timezone.utc)
    row = AssetGraphExecution(
        tenant_id=project.tenant_id,
        asset_key="entities",
        partition_key=str(document.id),
        dedupe_key=execution_dedupe_key("entities", str(document.id), project.tenant_id),
        status=status,
        attempts=1,
        source="test",
        last_started_at=now - timedelta(minutes=1),
        last_finished_at=now,
        next_attempt_at=now,
    )
    session.add(row)
    return row
