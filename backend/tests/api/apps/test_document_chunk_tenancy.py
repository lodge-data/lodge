"""Document chunk writes bind tenancy to the parent document/project."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


def _seed_document(
    db_session: Session,
    project: Project,
    *,
    tenant_id: uuid.UUID | None = None,
) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project.id,
        title="tenant-bound doc",
        source_path="/probe/tenant-bound",
        mime_type="text/plain",
        processing_status="complete",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


def test_create_chunk_uses_project_tenant_when_document_tenant_is_null(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    project_tenant_id = uuid.uuid4()
    project.tenant_id = project_tenant_id
    db_session.add(project)
    db_session.commit()
    doc = _seed_document(db_session, project)

    response = admin_client.post(
        f"/api/documents/{doc.id}/chunks",
        json={
            "document_id": str(doc.id),
            "content": "project-owned research text",
            "chunk_index": 0,
            "token_count": 4,
        },
    )

    assert response.status_code == 201, response.text
    chunk_id = uuid.UUID(response.json()["id"])
    chunk = db_session.get(DocumentChunk, chunk_id)
    assert chunk is not None
    assert chunk.tenant_id == project_tenant_id


def test_create_chunk_prefers_document_tenant_over_project_tenant(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    # A project saved before organizations existed has no tenant of its own. Row
    # security refuses a document whose tenant differs from a project that has one.
    project.tenant_id = None
    document_tenant_id = uuid.uuid4()
    db_session.add(project)
    db_session.commit()
    doc = _seed_document(db_session, project, tenant_id=document_tenant_id)

    response = admin_client.post(
        f"/api/documents/{doc.id}/chunks",
        json={
            "document_id": str(doc.id),
            "content": "document-owned research text",
            "chunk_index": 0,
            "token_count": 4,
        },
    )

    assert response.status_code == 201, response.text
    chunks = db_session.exec(
        select(DocumentChunk).where(col(DocumentChunk.document_id) == doc.id)
    ).all()
    assert len(chunks) == 1
    assert chunks[0].tenant_id == document_tenant_id


def test_list_elements_surfaces_structured_fields_in_document_order(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    doc = _seed_document(db_session, project, tenant_id=project.tenant_id)
    db_session.add(
        DocumentElement(
            document_id=doc.id,
            element_index=1,
            element_id="table-1",
            element_type="Table",
            text="Team Count\nResearch 12",
            text_as_html="<table><tr><th>Team</th><th>Count</th></tr></table>",
            parent_element_id="title-1",
            section_path=["Methods", "Sample"],
            page_number=2,
            metadata_json={"coordinates": {"points": [[0, 0], [1, 1]]}},
            tenant_id=doc.tenant_id,
        )
    )
    db_session.add(
        DocumentElement(
            document_id=doc.id,
            element_index=0,
            element_id="title-1",
            element_type="Title",
            text="Methods",
            text_as_html=None,
            parent_element_id=None,
            section_path=["Methods"],
            page_number=1,
            metadata_json={"category_depth": 0},
            tenant_id=doc.tenant_id,
        )
    )
    db_session.commit()

    response = admin_client.get(f"/api/documents/{doc.id}/elements")

    assert response.status_code == 200, response.text
    rows = response.json()
    assert [row["element_id"] for row in rows] == ["title-1", "table-1"]
    assert rows[0]["element_type"] == "Title"
    assert rows[0]["section_path"] == ["Methods"]
    assert rows[1]["element_type"] == "Table"
    assert rows[1]["text_as_html"] == "<table><tr><th>Team</th><th>Count</th></tr></table>"
    assert rows[1]["parent_element_id"] == "title-1"
    assert rows[1]["section_path"] == ["Methods", "Sample"]
    assert rows[1]["page_number"] == 2
    assert rows[1]["metadata_json"] == {"coordinates": {"points": [[0, 0], [1, 1]]}}
