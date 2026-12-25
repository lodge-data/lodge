from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    EntityResolutionContract,
)
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.projects.projects import Project
from backend.modules.asset_graph.dispatch.status import execution_dedupe_key
from backend.modules.assets import AssetKind
from backend.modules.ontology.e2e_scale.unstructured import (
    _cross_document_same_name_merge_count_sql,
    _cross_document_same_name_merge_sql,
    unstructured_scope_failures,
    unstructured_scope_validation,
)
from backend.modules.ontology.identity_resolution.contracts import seed_identity_namespaces
from backend.modules.ontology.identity_resolution.hard_ids.single_hard_id import (
    _SINGLE_HARD_IDENTIFIER_AGGREGATE_SQL,
)
from backend.modules.ontology.projection.contract import start_projection_run
from backend.modules.ontology.source_entities.contributions import (
    project_source_entity_contribution,
    upsert_source_entity_contribution,
)
from backend.modules.ontology.stress_fixture.relationships import (
    document_relationship_statement_steps,
    index_document_relationship_entities_sql,
    stage_document_relationship_entities_sql,
    stage_document_relationships_sql,
)


def test_unstructured_scope_flags_cross_document_same_name_merge_without_hard_id(
    db_session: Session,
    project: Project,
) -> None:
    first_document = _document(db_session, project, title="First document")
    second_document = _document(db_session, project, title="Second document")
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="institution",
            canonical_name="Shared Institute",
            aliases=["Shared Institute"],
            properties={},
            mention_count=2,
            source_documents=[str(first_document.id), str(second_document.id)],
            context_summary="Legacy cross-document same-name merge.",
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=first_document.id,
            projector_id="document_entity_projector:test",
            write_scope="document_entity_projector:test",
        )
    )
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["cross_document_same_name_merges_without_hard_ids"] == 1
    assert unstructured_scope_failures(validation) == [
        "document projection has 1 cross-document same-name merge(s) without hard identifiers"
    ]


def test_unstructured_scope_allows_cross_document_hard_identifier_merge(
    db_session: Session,
    project: Project,
) -> None:
    first_document = _document(db_session, project, title="First document")
    first_contribution = _document_contribution(
        db_session,
        project,
        document=first_document,
        contribution_key="doc:first-hard-id",
        name="Shared Institute",
    )
    first_entity = project_source_entity_contribution(
        db_session,
        contribution=first_contribution.contribution,
        source_document_id=first_document.id,
        projection_envelope=first_contribution.envelope,
    ).entity
    namespace = {row.name: row for row in seed_identity_namespaces(db_session, tenant_id=None)}[
        "ror_id"
    ]
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="institution",
            version=1,
            enabled=True,
            strategy="deterministic_only",
            hard_identifier_namespaces=["ror_id"],
            weak_identifier_namespaces=[],
        )
    )
    db_session.flush()
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=first_entity.id,
            entity_type_name="institution",
            namespace_id=namespace.id,
            namespace_name="ror_id",
            raw_value="https://ror.org/03yrm5c26",
            normalized_value="03yrm5c26",
            ontology_entity_contribution_id=first_contribution.contribution.id,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=first_entity.source_asset_id,
            validation_status="valid",
        )
    )
    second_document = _document(db_session, project, title="Second document")
    second_contribution = _document_contribution(
        db_session,
        project,
        document=second_document,
        contribution_key="doc:second-hard-id",
        name="Shared Institute",
    )
    db_session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="institution",
            namespace_id=namespace.id,
            namespace_name="ror_id",
            raw_value="https://ror.org/03yrm5c26",
            normalized_value="03yrm5c26",
            ontology_entity_contribution_id=second_contribution.contribution.id,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=second_document.id,
            validation_status="valid",
        )
    )
    db_session.flush()

    project_source_entity_contribution(
        db_session,
        contribution=second_contribution.contribution,
        merge_with_entity_id=first_entity.id,
        source_document_id=second_document.id,
        projection_envelope=second_contribution.envelope,
    )
    _execution(db_session, project, first_document, status=AssetGraphExecutionStatus.SUCCEEDED)
    _execution(db_session, project, second_document, status=AssetGraphExecutionStatus.SUCCEEDED)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["cross_document_same_name_merges_without_hard_ids"] == 0
    assert unstructured_scope_failures(validation) == []


def test_unstructured_scope_cross_document_audit_is_aggregate_first() -> None:
    query = _cross_document_same_name_merge_sql()
    count_query = _cross_document_same_name_merge_count_sql()

    assert "hard_namespaces AS MATERIALIZED" in query
    assert "hard_identifier_entities AS MATERIALIZED" in query
    assert "violating_groups AS MATERIALIZED" in query
    assert "limited_violations AS MATERIALIZED" in query
    assert "FROM entities e" in query
    assert "cardinality(coalesce(e.source_documents, ARRAY[]::varchar[])) > 1" in query
    assert "FROM entity_resolution_contracts contract" in query
    assert "jsonb_array_elements_text" in query
    assert "contract.hard_identifier_namespaces" in query
    assert "LEFT JOIN hard_identifier_entities" in query
    assert "hard_identifier_entities.entity_id = e.id" in query
    assert "LEFT JOIN entity_identifier_claims" not in query
    assert "array_agg" not in query.split("limited_violations AS MATERIALIZED")[0]
    assert "SELECT count(*)::bigint AS violation_count" in count_query
    assert "array_agg" not in count_query


def test_unstructured_scope_flags_document_relationship_integrity_failures() -> None:
    validation = {
        "enabled": True,
        "document_relationships": 3,
        "document_relationship_contributions": 2,
        "document_entity_unprojected_contributions": 12,
        "document_entity_missing_entities": 13,
        "document_entity_missing_source_locators": 14,
        "document_entity_missing_evidence_locators": 15,
        "document_entity_missing_source_documents": 16,
        "document_entity_missing_evidence_chunks": 17,
        "document_entity_document_contribution_mismatches": 18,
        "document_entity_attribution_source_mismatches": 19,
        "document_entity_read_model_source_mismatches": 20,
        "document_relationship_unbound_contributions": 1,
        "document_relationship_missing_relationships": 2,
        "document_relationship_missing_source_locators": 3,
        "document_relationship_missing_evidence_locators": 4,
        "document_relationship_missing_or_archived_endpoints": 5,
        "document_relationship_read_model_endpoint_mismatches": 6,
        "document_relationship_read_model_source_mismatches": 7,
        "document_relationship_missing_source_documents": 8,
        "document_relationship_missing_evidence_chunks": 9,
        "document_relationship_endpoint_source_document_mismatches": 10,
        "document_relationship_self_loops": 11,
        "document_entity_execution_queue": {
            "documents_without_execution": 20,
            "queued": 21,
            "running": 22,
            "dead_letter": 23,
            "cancelled": 24,
            "stale_succeeded_executions": 25,
        },
    }

    assert unstructured_scope_failures(validation) == [
        "document projection queue has 20 eligible document(s) without an entities execution",
        "document projection queue has 21 queued entities execution(s)",
        "document projection queue has 22 running entities execution(s)",
        "document projection queue has 23 dead-lettered entities execution(s)",
        "document projection queue has 24 cancelled entities execution(s)",
        "document projection queue has 25 stale succeeded entities execution(s)",
        "document projection has 12 unprojected document entity contribution(s)",
        "document projection has 13 document entity contribution missing entity(s)",
        "document projection has 14 document entity contribution missing source locator(s)",
        "document projection has 15 document entity contribution missing evidence locator(s)",
        "document projection has 16 document entity contribution missing source document(s)",
        "document projection has 17 document entity contribution missing evidence chunk(s)",
        "document projection has 18 document entity contribution missing document attribution(s)",
        "document projection has 19 document entity attribution source mismatch(s)",
        "document projection has 20 document entity read-model source mismatch(s)",
        "document projection has 1 unbound document relationship contribution(s)",
        "document projection has 2 document relationship contribution pointing at missing edge(s)",
        "document projection has 3 document relationship contribution missing source locator(s)",
        "document projection has 4 document relationship contribution missing evidence locator(s)",
        "document projection has 5 document relationship contribution "
        "missing or archived endpoint(s)",
        "document projection has 6 document relationship read-model endpoint mismatch(s)",
        "document projection has 7 document relationship read-model source mismatch(s)",
        "document projection has 8 document relationship contribution missing source document(s)",
        "document projection has 9 document relationship contribution missing evidence chunk(s)",
        "document projection has 10 document relationship endpoint missing from source document(s)",
        "document projection has 11 document relationship self-loop(s)",
        "document projection relationship contribution count 2 != canonical relationship count 3",
    ]


def test_unstructured_scope_counts_document_entity_integrity_failures(
    db_session: Session,
    project: Project,
) -> None:
    document = _document(db_session, project, title="Malformed source")
    db_session.add(
        OntologyEntityContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=document.id,
            contribution_key="malformed-doc-entity",
            extractor_id="document_entity_projector",
            entity_type="institution",
            entity_name="Missing Evidence Institute",
            entity_properties={},
            status="extracted",
            projector_id="document_entity_projector:test",
            write_scope=f"document_entity_projector:document:{document.id}",
        )
    )
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["document_entity_contributions"] == 1
    assert validation["document_entity_unprojected_contributions"] == 1
    assert validation["document_entity_missing_source_locators"] == 1
    assert validation["document_entity_missing_evidence_locators"] == 1
    assert validation["document_entity_missing_evidence_chunks"] == 1
    assert validation["document_entity_missing_source_documents"] == 0
    assert (
        "document projection has 1 document entity contribution missing source locator(s)"
        in unstructured_scope_failures(validation)
    )


def test_document_relationship_staging_is_aggregate_first() -> None:
    entity_query = stage_document_relationship_entities_sql()
    index_query = index_document_relationship_entities_sql()
    query = stage_document_relationships_sql()
    step_names = [name for name, _ in document_relationship_statement_steps()]

    assert step_names[:6] == [
        "stage_document_relationship_entities",
        "index_document_relationship_entities",
        "stage_document_relationships",
        "insert_document_relationship_documents",
        "insert_document_relationship_chunks",
        "insert_document_relationship_endpoint_mentions",
    ]
    assert "CREATE TEMP TABLE stress_document_entities" in entity_query
    assert "GROUP BY entity_id" in entity_query
    assert "CREATE UNIQUE INDEX stress_document_entities_entity_index_idx" in index_query
    assert "ANALYZE stress_document_entities" in index_query
    assert "entity_stats AS" in query
    assert "SELECT count(*)::bigint AS entity_count" in query
    assert "FROM stress_document_entities" in query
    assert "CROSS JOIN entity_stats" in query
    assert "CROSS JOIN document_entities" not in query
    assert "WITH document_entities AS" not in query
    assert "array_agg" not in query
    assert "SELECT DISTINCT entity_id, document_id, chunk_id, entity_name" not in query
    assert "GROUP BY g" not in query
    assert "HAVING max(entity_count)" not in query
    assert "'stress_document_relationship_source_doc'" in query
    assert "'stress_document_relationship_source_chunk'" in query
    assert "'chunk_id'" in query


def test_single_hard_identifier_preflight_is_aggregate_first() -> None:
    query = _SINGLE_HARD_IDENTIFIER_AGGREGATE_SQL

    assert "HAVING count(DISTINCT claim.entity_id) > 1" in query
    assert "coalesce(sum(entity_count - 1), 0)::bigint AS candidate_pairs" in query
    assert "JOIN entities" not in query
    assert "candidate_pairs AS" not in query
    assert "first_value(entity_id)" not in query


class _DocumentContribution:
    def __init__(self, contribution, envelope) -> None:
        self.contribution = contribution
        self.envelope = envelope


def _project_document_entity(
    session: Session,
    project: Project,
    *,
    document: Document,
    contribution_key: str,
    name: str,
):
    document_contribution = _document_contribution(
        session,
        project,
        document=document,
        contribution_key=contribution_key,
        name=name,
    )
    return project_source_entity_contribution(
        session,
        contribution=document_contribution.contribution,
        source_document_id=document.id,
        projection_envelope=document_contribution.envelope,
    ).entity


def _document_contribution(
    session: Session,
    project: Project,
    *,
    document: Document,
    contribution_key: str,
    name: str,
) -> _DocumentContribution:
    chunk = DocumentChunk(
        document_id=document.id,
        chunk_index=0,
        content=f"{name} appears in this page.",
        token_count=6,
    )
    document.chunk_count = max(document.chunk_count, 1)
    session.add(document)
    session.add(chunk)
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
        entity_name=name,
        entity_properties={},
        evidence_text=chunk.content,
        evidence_locator={"chunk_id": str(chunk.id)},
        projection_envelope=envelope,
    )
    return _DocumentContribution(contribution, envelope)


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
    last_finished_at: datetime | None = None,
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
        last_finished_at=last_finished_at if last_finished_at is not None else now,
        next_attempt_at=now,
    )
    session.add(row)
    return row
