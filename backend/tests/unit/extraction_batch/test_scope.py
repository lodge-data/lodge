"""Scope resolution tests: all / never_run / stale / selected + counts."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.asset_graph.dispatch.status import execution_dedupe_key
from backend.modules.ontology.extraction_batch.scope import (
    count_batch_scope,
    resolve_batch_scope,
)
from backend.tests.support.ontology_extraction_contracts import configure_document_extraction

_BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _doc(
    session: Session,
    project: Project,
    *,
    updated_at: datetime,
    chunk_count: int = 1,
    processing_status: str = "complete",
    kind: str = "text",
) -> Document:
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="scope-doc",
        source_path=f"/docs/{uuid.uuid4().hex}.txt",
        mime_type="text/plain",
        kind=kind,
        processing_status=processing_status,
        chunk_count=chunk_count,
        updated_at=updated_at,
    )
    session.add(document)
    configure_document_extraction(session, document)
    session.commit()
    return document


def _succeeded(
    session: Session, project: Project, document: Document, *, last_finished_at: datetime
) -> None:
    session.add(
        AssetGraphExecution(
            tenant_id=project.tenant_id,
            asset_key="entities",
            partition_key=str(document.id),
            dedupe_key=execution_dedupe_key("entities", str(document.id), project.tenant_id),
            status=AssetGraphExecutionStatus.SUCCEEDED,
            attempts=1,
            source="test",
            last_finished_at=last_finished_at,
        )
    )
    session.commit()


def _seed(db_session: Session, project: Project) -> dict[str, Document]:
    never = _doc(db_session, project, updated_at=_BASE)
    fresh = _doc(db_session, project, updated_at=_BASE)
    _succeeded(db_session, project, fresh, last_finished_at=_BASE + timedelta(hours=1))
    stale = _doc(db_session, project, updated_at=_BASE + timedelta(hours=2))
    _succeeded(db_session, project, stale, last_finished_at=_BASE + timedelta(hours=1))
    no_chunks = _doc(db_session, project, updated_at=_BASE, chunk_count=0)
    return {"never": never, "fresh": fresh, "stale": stale, "no_chunks": no_chunks}


def _resolve(db_session: Session, project: Project, kind: str, ids=None) -> set[str]:
    return {
        str(value)
        for value in resolve_batch_scope(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            scope_kind=kind,
            document_ids=ids,
        )
    }


def test_scope_all_returns_every_eligible_document(db_session: Session, project: Project) -> None:
    docs = _seed(db_session, project)
    resolved = _resolve(db_session, project, "all")
    assert resolved == {str(docs["never"].id), str(docs["fresh"].id), str(docs["stale"].id)}
    # The chunk-less document is not extractable, so it is excluded.
    assert str(docs["no_chunks"].id) not in resolved
    assert (
        count_batch_scope(
            db_session, project_id=project.id, tenant_id=project.tenant_id, scope_kind="all"
        )
        == 3
    )


def test_scope_never_run_only_documents_without_success(
    db_session: Session, project: Project
) -> None:
    docs = _seed(db_session, project)
    resolved = _resolve(db_session, project, "never_run")
    assert resolved == {str(docs["never"].id)}
    assert (
        count_batch_scope(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            scope_kind="never_run",
        )
        == 1
    )


def test_scope_stale_only_changed_since_last_success(db_session: Session, project: Project) -> None:
    docs = _seed(db_session, project)
    resolved = _resolve(db_session, project, "stale")
    assert resolved == {str(docs["stale"].id)}
    assert (
        count_batch_scope(
            db_session, project_id=project.id, tenant_id=project.tenant_id, scope_kind="stale"
        )
        == 1
    )


def test_scope_selected_validates_ids_to_project(
    db_session: Session, project: Project, admin_user
) -> None:
    docs = _seed(db_session, project)
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="other",
        description="",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.commit()
    foreign = _doc(db_session, other_project, updated_at=_BASE)

    requested = [
        docs["never"].id,
        docs["no_chunks"].id,  # ineligible (chunk_count=0) -> dropped (B6)
        foreign.id,  # different project -> dropped
        uuid.uuid4(),  # nonexistent -> dropped
    ]
    resolved = resolve_batch_scope(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        scope_kind="selected",
        document_ids=requested,
    )
    # Selected applies the same eligibility predicate as the other scopes, so an
    # ineligible (chunk-less) selected doc is excluded rather than dispatched as
    # a no-op success. Foreign + nonexistent ids are dropped too; order kept.
    assert resolved == [docs["never"].id]
    assert (
        count_batch_scope(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            scope_kind="selected",
            document_ids=requested,
        )
        == 1
    )


def test_scope_selected_empty_is_empty(db_session: Session, project: Project) -> None:
    _seed(db_session, project)
    assert (
        resolve_batch_scope(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            scope_kind="selected",
            document_ids=[],
        )
        == []
    )


@pytest.fixture(autouse=True)
def extraction_agent_available(monkeypatch):
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent", lambda session: True
    )
