"""Tests for the UNO-routed export path on docx-backed workspaces.

Covers the iter-10 rewire: workspaces with ``blob_key`` populated go
through the UNO sidecar for html/pdf/odt conversion, return the blob
bytes directly for ``format=docx``, and read the cached
materialized_text for ``format=markdown``. Legacy BlockNote
workspaces (no blob_key) keep the previous in-process renderer path
— covered by the pre-existing test_document_workspace_attachments_export
suite, which we re-run here to confirm no regression.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.core.wopi.uno_client as uno_client
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.modules.object_storage import get_object_storage

pytestmark = pytest.mark.usefixtures("async_redis")


_DOCX_BYTES = b"PK\x03\x04fake-docx-fixture"


def _seed_docx_workspace(
    db_session: Session,
    project: Project,
    *,
    cached_markdown: str = "# Cached title\n\nCached body text.",
) -> DocumentWorkspace:
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Q4 plan",
        materialized_text=cached_markdown,
        legacy_blocknote_json={},
        settings_json={},
    )
    workspace.blob_key = f"document-workspaces/{workspace.id}/v1.docx"
    workspace.blob_etag = "etag-1"
    workspace.format = "docx"
    workspace.size_bytes = len(_DOCX_BYTES)
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    get_object_storage().put(
        workspace.blob_key,  # type: ignore[arg-type]
        _DOCX_BYTES,
        content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    return workspace


def _stub_convert(monkeypatch, *, format_to_output: dict[str, bytes]) -> dict[str, list[str]]:
    """Replace uno_client.convert with a fake that returns
    pre-canned bytes per requested format. Returns a calls log so
    tests can assert the correct format was requested."""
    calls: dict[str, list[str]] = {"formats": []}

    def _fake_convert(input_bytes: bytes, *, to_format: str) -> bytes:
        calls["formats"].append(to_format)
        if to_format not in format_to_output:
            raise AssertionError(f"unexpected to_format={to_format}")
        return format_to_output[to_format]

    monkeypatch.setattr(uno_client, "convert", _fake_convert)
    return calls


# ---------------------------------------------------------------------------
# Docx-backed workspace routes
# ---------------------------------------------------------------------------


def test_export_docx_returns_blob_bytes_directly(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch
) -> None:
    """format=docx skips UNO entirely — just streams the blob."""
    workspace = _seed_docx_workspace(db_session, project)
    calls = _stub_convert(monkeypatch, format_to_output={})

    response = admin_client.get(
        f"/api/document-workspaces/{workspace.id}/export",
        params={"format": "docx"},
    )
    assert response.status_code == 200, response.text
    assert response.content == _DOCX_BYTES
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert 'filename="Q4-plan.docx"' in response.headers["content-disposition"]
    # No UNO call: direct passthrough.
    assert calls["formats"] == []


def test_export_pdf_routes_through_uno(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch
) -> None:
    workspace = _seed_docx_workspace(db_session, project)
    calls = _stub_convert(monkeypatch, format_to_output={"pdf": b"%PDF-1.7 fake bytes"})

    response = admin_client.get(
        f"/api/document-workspaces/{workspace.id}/export",
        params={"format": "pdf"},
    )
    assert response.status_code == 200, response.text
    assert response.content == b"%PDF-1.7 fake bytes"
    assert response.headers["content-type"] == "application/pdf"
    assert 'filename="Q4-plan.pdf"' in response.headers["content-disposition"]
    assert calls["formats"] == ["pdf"]


def test_export_html_routes_through_uno(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch
) -> None:
    workspace = _seed_docx_workspace(db_session, project)
    calls = _stub_convert(
        monkeypatch,
        format_to_output={"html": b"<html><body>Q4 plan body</body></html>"},
    )

    response = admin_client.get(
        f"/api/document-workspaces/{workspace.id}/export",
        params={"format": "html"},
    )
    assert response.status_code == 200, response.text
    assert b"Q4 plan body" in response.content
    assert response.headers["content-type"].startswith("text/html")
    assert calls["formats"] == ["html"]


def test_export_odt_routes_through_uno(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch
) -> None:
    workspace = _seed_docx_workspace(db_session, project)
    calls = _stub_convert(monkeypatch, format_to_output={"odt": b"PK\x03\x04odt-fake"})

    response = admin_client.get(
        f"/api/document-workspaces/{workspace.id}/export",
        params={"format": "odt"},
    )
    assert response.status_code == 200, response.text
    assert response.content == b"PK\x03\x04odt-fake"
    assert response.headers["content-type"].startswith("application/vnd.oasis.opendocument.text")
    assert calls["formats"] == ["odt"]


def test_export_markdown_returns_cached_materialized_text(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch
) -> None:
    """format=markdown uses the cached materialized_text — kept fresh
    by the reextract worker. Skips UNO entirely."""
    workspace = _seed_docx_workspace(
        db_session, project, cached_markdown="# Fresh from reextract\n\nWorker-cached body."
    )
    calls = _stub_convert(monkeypatch, format_to_output={})

    response = admin_client.get(
        f"/api/document-workspaces/{workspace.id}/export",
        params={"format": "markdown"},
    )
    assert response.status_code == 200, response.text
    assert response.text == "# Fresh from reextract\n\nWorker-cached body."
    assert response.headers["content-type"].startswith("text/markdown")
    assert calls["formats"] == []


# ---------------------------------------------------------------------------
# Sidecar failure modes
# ---------------------------------------------------------------------------


def test_export_returns_503_when_uno_sidecar_unavailable(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch
) -> None:
    workspace = _seed_docx_workspace(db_session, project)

    def _unavailable(*_a: Any, **_kw: Any) -> bytes:
        raise uno_client.UnoSidecarUnavailable("sidecar down")

    monkeypatch.setattr(uno_client, "convert", _unavailable)

    response = admin_client.get(
        f"/api/document-workspaces/{workspace.id}/export",
        params={"format": "pdf"},
    )
    assert response.status_code == 503
    assert "temporarily unavailable" in response.json()["detail"]


def test_export_returns_503_when_uno_sidecar_5xx(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch
) -> None:
    workspace = _seed_docx_workspace(db_session, project)

    def _err(*_a: Any, **_kw: Any) -> bytes:
        raise uno_client.UnoSidecarError(status=500, detail="soffice crashed")

    monkeypatch.setattr(uno_client, "convert", _err)

    response = admin_client.get(
        f"/api/document-workspaces/{workspace.id}/export",
        params={"format": "pdf"},
    )
    assert response.status_code == 503


# ---------------------------------------------------------------------------
# Legacy BlockNote workspace — no blob_key
# ---------------------------------------------------------------------------


def test_export_docx_rejects_blocknote_workspace(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """A workspace without blob_key can't produce a docx. The endpoint
    must surface a clear 400, not a 5xx — the user's UI should show
    "this workspace needs to be migrated" rather than a generic error."""
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Legacy memo",
        materialized_text="legacy content",
        legacy_blocknote_json={
            "format": "blocknote",
            "blocks": [
                {
                    "id": "p",
                    "type": "paragraph",
                    "props": {},
                    "content": [{"type": "text", "text": "legacy content", "styles": {}}],
                    "children": [],
                }
            ],
        },
        settings_json={},
    )
    db_session.add(workspace)
    db_session.commit()

    response = admin_client.get(
        f"/api/document-workspaces/{workspace.id}/export",
        params={"format": "docx"},
    )
    assert response.status_code == 400
    assert "docx-backed" in response.json()["detail"]


def test_export_markdown_still_works_on_blocknote_workspace(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """Markdown export on a legacy BlockNote workspace falls back to the
    in-process renderer. Critical for kill-switch rollback users."""
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="Legacy memo",
        materialized_text="# Legacy\n\nBody",
        legacy_blocknote_json={"format": "blocknote", "blocks": []},
        settings_json={},
    )
    db_session.add(workspace)
    db_session.commit()

    response = admin_client.get(
        f"/api/document-workspaces/{workspace.id}/export",
        params={"format": "markdown"},
    )
    assert response.status_code == 200
    assert response.text == "# Legacy\n\nBody"
