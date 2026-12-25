"""Re-uploading a Main document's file from a branch never answers 500.

``POST /api/documents/upload`` deduplicates on (project, source path): an upload
whose filename matches an existing document re-processes that document. From a
branch the existing document is Main's, so the re-upload is a write against a
Main-owned record. These tests run it twice on a fresh branch (first and second
edit) and pin that Main's document keeps its content.
"""

from __future__ import annotations

import io
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.ingestion.tracker import compute_hash, record_processed
from backend.models.documents.documents import Document
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.tests.api.apps.test_upload_deferred import (  # noqa: F401 - fixtures
    ingestion_pipeline,
    stub_process_upload_send,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_MAIN_TEXT = b"Harbor City Bank opened its Madison branch in 1998. " * 8


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"docs-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _upload(client: TestClient, project: Project, data: bytes, headers: dict[str, str]):
    return client.post(
        "/api/documents/upload",
        files={"file": ("notes.txt", io.BytesIO(data), "text/plain")},
        data={"project_id": str(project.id)},
        headers=headers,
    )


def test_reuploading_a_main_document_on_a_branch_leaves_main_alone(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    session_factory,
    redis_client,
    ingestion_pipeline: IngestionPipeline,  # noqa: F811
    stub_process_upload_send: list[dict],  # noqa: F811
) -> None:
    with session_factory() as session:
        main_doc = record_processed(
            session,
            source_path="notes.txt",
            title="notes.txt",
            mime_type="text/plain",
            project_id=project.id,
            content_hash=compute_hash(_MAIN_TEXT),
            chunk_count=1,
            processing_status="complete",
            snapshot_on_complete=False,
        )
        main_id = main_doc.id
    branch = _branch(db_session, project)
    headers = {"X-Lodge-Branch-Id": str(branch.id)}

    for attempt in (1, 2):
        edited = _MAIN_TEXT + f"Revised on the branch, edit {attempt}. ".encode() * 8
        response = _upload(admin_client, project, edited, headers)
        assert response.status_code < 500, f"attempt {attempt}: {response.text[:500]}"
        assert response.status_code == 200, f"attempt {attempt}: {response.text[:500]}"

    db_session.expire_all()
    main = db_session.get(Document, main_id)
    assert main is not None
    assert main.project_branch_id is None
    assert main.content_hash == compute_hash(_MAIN_TEXT)
    branch_docs = db_session.exec(
        select(Document)
        .where(col(Document.project_id) == project.id)
        .where(col(Document.project_branch_id) == branch.id)
        .execution_options(include_all_project_branches=True)
    ).all()
    assert len(branch_docs) == 1
