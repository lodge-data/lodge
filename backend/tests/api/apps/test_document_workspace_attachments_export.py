from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.documents.workspace_attachments import DocumentWorkspaceAttachment
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.modules.object_storage import get_object_storage

pytestmark = pytest.mark.usefixtures("async_redis")


def _workspace(session: Session, project: Project) -> DocumentWorkspace:
    attachment_url = f"/api/document-workspaces/{uuid.uuid4()}/attachments/{uuid.uuid4()}/content"
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Research memo",
        materialized_text="# Summary\n\nPlain export body",
        legacy_blocknote_json={
            "format": "blocknote",
            "schema_version": 1,
            "blocks": [
                {
                    "id": "heading",
                    "type": "heading",
                    "props": {"level": 1},
                    "content": [{"type": "text", "text": "Summary", "styles": {}}],
                    "children": [],
                },
                {
                    "id": "paragraph",
                    "type": "paragraph",
                    "props": {},
                    "content": [
                        {
                            "type": "text",
                            "text": "Body with <script>blocked</script>",
                            "styles": {"bold": True},
                        }
                    ],
                    "children": [],
                },
                {
                    "id": "image",
                    "type": "image",
                    "props": {
                        "url": attachment_url,
                        "caption": "Figure",
                    },
                    "content": [],
                    "children": [],
                },
            ],
        },
    )
    session.add(workspace)
    session.commit()
    session.refresh(workspace)
    return workspace


def test_upload_document_workspace_attachment_returns_stable_authenticated_url(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _workspace(db_session, project)

    upload = admin_client.post(
        f"/api/document-workspaces/{workspace.id}/attachments",
        files={"file": ("note.txt", b"hello attachment", "text/plain")},
    )

    assert upload.status_code == 201, upload.text
    body = upload.json()
    assert body["filename"] == "note.txt"
    assert body["content_type"] == "text/plain"
    assert body["size_bytes"] == len(b"hello attachment")
    assert body["url"] == (
        f"/api/document-workspaces/{workspace.id}/attachments/{body['id']}/content"
    )
    assert "token" not in body["url"].lower()

    row = db_session.get(DocumentWorkspaceAttachment, uuid.UUID(body["id"]))
    assert row is not None
    download = admin_client.get(body["url"])
    assert download.status_code == 200, download.text
    assert download.content == b"hello attachment"
    assert download.headers["content-type"].startswith("text/plain")

    get_object_storage().delete(row.blob_key)


@pytest.mark.parametrize(
    ("filename", "body", "content_type"),
    [
        ("run.sh", b"echo bad", "application/x-sh"),
        ("inline.html", b"<script>alert(1)</script>", "text/html"),
        ("inline.svg", b"<svg><script>alert(1)</script></svg>", "image/svg+xml"),
    ],
)
def test_upload_document_workspace_attachment_rejects_unsupported_file_type(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    filename: str,
    body: bytes,
    content_type: str,
) -> None:
    workspace = _workspace(db_session, project)

    res = admin_client.post(
        f"/api/document-workspaces/{workspace.id}/attachments",
        files={"file": (filename, body, content_type)},
    )

    assert res.status_code == 415, res.text


def test_export_document_workspace_markdown_and_html(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _workspace(db_session, project)

    markdown = admin_client.get(
        f"/api/document-workspaces/{workspace.id}/export",
        params={"format": "markdown"},
    )
    html = admin_client.get(
        f"/api/document-workspaces/{workspace.id}/export",
        params={"format": "html"},
    )

    assert markdown.status_code == 200, markdown.text
    assert markdown.headers["content-type"].startswith("text/markdown")
    assert markdown.text == "# Summary\n\nPlain export body"
    assert 'filename="Research-memo.md"' in markdown.headers["content-disposition"]

    assert html.status_code == 200, html.text
    assert html.headers["content-type"].startswith("text/html")
    assert "<h1>Summary</h1>" in html.text
    assert "&lt;script&gt;blocked&lt;/script&gt;" in html.text
    assert "<script>blocked</script>" not in html.text
    assert "/api/document-workspaces/" in html.text
    assert "token=" not in html.text.lower()
