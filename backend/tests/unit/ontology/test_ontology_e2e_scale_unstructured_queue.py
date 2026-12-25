from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlmodel import Session

from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.modules.asset_graph.dispatch.status import execution_dedupe_key
from backend.modules.ontology.e2e_scale.unstructured import (
    unstructured_scope_failures,
    unstructured_scope_validation,
)
from backend.modules.ontology.e2e_scale.unstructured.queue import _queue_health_sql


def test_unstructured_scope_requires_complete_document_entity_execution_queue(
    db_session: Session,
    project: Project,
) -> None:
    ready_document = _document_with_chunk(db_session, project, title="Ready document")
    queued_document = _document_with_chunk(db_session, project, title="Queued document")
    stale_document = _document_with_chunk(db_session, project, title="Stale document")
    started = datetime.now(timezone.utc) - timedelta(hours=2)
    _execution(db_session, project, ready_document, status=AssetGraphExecutionStatus.SUCCEEDED)
    _execution(db_session, project, queued_document, status=AssetGraphExecutionStatus.QUEUED)
    _execution(
        db_session,
        project,
        stale_document,
        status=AssetGraphExecutionStatus.SUCCEEDED,
        last_finished_at=started,
    )
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    queue = validation["document_entity_execution_queue"]
    assert queue["eligible_documents"] == 3
    assert queue["executions"] == 3
    assert queue["succeeded"] == 2
    assert queue["queued"] == 1
    assert queue["documents_without_execution"] == 0
    assert queue["stale_succeeded_executions"] == 1
    failures = unstructured_scope_failures(validation)
    assert "document projection queue has 1 queued entities execution(s)" in failures
    assert "document projection queue has 1 stale succeeded entities execution(s)" in failures


def test_unstructured_scope_flags_eligible_documents_without_entities_execution(
    db_session: Session,
    project: Project,
) -> None:
    _document_with_chunk(db_session, project, title="Unqueued document")

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    assert validation["document_entity_execution_queue"]["eligible_documents"] == 1
    assert validation["document_entity_execution_queue"]["documents_without_execution"] == 1
    assert (
        "document projection queue has 1 eligible document(s) without an entities execution"
        in unstructured_scope_failures(validation)
    )


def test_unstructured_scope_flags_invalid_document_execution_dedupe_keys(
    db_session: Session,
    project: Project,
) -> None:
    document = _document_with_chunk(db_session, project, title="Bad dedupe document")
    execution = _execution(
        db_session,
        project,
        document,
        status=AssetGraphExecutionStatus.SUCCEEDED,
    )
    execution.dedupe_key = f"bad:{uuid.uuid4()}"
    db_session.add(execution)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    queue = validation["document_entity_execution_queue"]
    assert queue["eligible_documents"] == 1
    assert queue["invalid_dedupe_key_executions"] == 1
    assert (
        "document projection queue has 1 entities execution(s) with invalid dedupe key"
        in unstructured_scope_failures(validation)
    )


def test_unstructured_scope_flags_multiple_document_entity_executions(
    db_session: Session,
    project: Project,
) -> None:
    document = _document_with_chunk(db_session, project, title="Duplicate execution document")
    _execution(db_session, project, document, status=AssetGraphExecutionStatus.SUCCEEDED)
    duplicate = _execution(
        db_session,
        project,
        document,
        status=AssetGraphExecutionStatus.SUCCEEDED,
    )
    duplicate.dedupe_key = f"duplicate:{uuid.uuid4()}"
    db_session.add(duplicate)
    db_session.flush()

    validation = unstructured_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        sample_size=5,
    )

    queue = validation["document_entity_execution_queue"]
    assert queue["eligible_documents"] == 1
    assert queue["executions"] == 2
    assert queue["documents_with_multiple_executions"] == 1
    assert queue["invalid_dedupe_key_executions"] == 1
    failures = unstructured_scope_failures(validation)
    assert (
        "document projection queue has 1 document(s) with multiple entities executions"
        in failures
    )
    assert (
        "document projection queue has 1 entities execution(s) with invalid dedupe key"
        in failures
    )


def test_unstructured_queue_health_sql_rolls_up_executions_before_join() -> None:
    query = _queue_health_sql()

    assert "document_rollups AS (" in query
    assert "GROUP BY d.id, d.latest_document_updated_at" in query
    assert "FROM document_rollups d" in query
    assert "scoped_executions" not in query
    assert "execution_counts" not in query
    assert "document_chunks" not in query
    assert "OR :tenant_id IS NULL" not in query
    assert "OR e.tenant_id IS NULL" not in query


def _document_with_chunk(session: Session, project: Project, *, title: str) -> Document:
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"/docs/{title.lower().replace(' ', '-')}.txt",
        mime_type="text/plain",
        processing_status="complete",
        kind="text",
        chunk_count=1,
    )
    session.add(document)
    session.flush()
    session.add(
        DocumentChunk(
            tenant_id=project.tenant_id,
            document_id=document.id,
            chunk_index=0,
            content=f"{title} content",
            token_count=3,
        )
    )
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
