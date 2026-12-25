"""Integration tests for the report-export endpoint."""

from __future__ import annotations

import io
import uuid

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _seed_document(db_session: Session, project: Project, title: str) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title=title,
        source_path=f"/tmp/{title}",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


class TestExportEndpoint:
    def test_export_pdf_round_trip(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project, "cited.pdf")
        created = admin_client.post(
            f"/api/projects/{project.id}/reports",
            json={
                "title": "Q1 Findings",
                "body_markdown": "# Intro\n\nResults.",
                "asset_refs": [{"kind": "document", "id": str(doc.id), "label": "Fig 1"}],
            },
        ).json()
        res = admin_client.get(
            f"/api/projects/{project.id}/reports/{created['id']}/export",
            params={"format": "pdf"},
        )
        assert res.status_code == 200
        assert res.headers["content-type"] == "application/pdf"
        assert res.headers["content-disposition"].startswith("attachment")
        assert "Q1_Findings.pdf" in res.headers["content-disposition"]
        assert res.content.startswith(b"%PDF-")
        # Extract text via pypdf since reportlab compresses streams.
        reader = PdfReader(io.BytesIO(res.content))
        text = "\n".join(p.extract_text() or "" for p in reader.pages)
        assert "cited.pdf" in text

    def test_export_docx_round_trip(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project, "cited.pdf")
        created = admin_client.post(
            f"/api/projects/{project.id}/reports",
            json={
                "title": "Q1 Findings",
                "body_markdown": "Body text.",
                "asset_refs": [{"kind": "document", "id": str(doc.id), "label": "Fig 1"}],
            },
        ).json()
        res = admin_client.get(
            f"/api/projects/{project.id}/reports/{created['id']}/export",
            params={"format": "docx"},
        )
        assert res.status_code == 200
        assert (
            res.headers["content-type"]
            == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        assert "Q1_Findings.docx" in res.headers["content-disposition"]
        # Reload via python-docx to confirm it's parseable and
        # the asset name is present.
        reloaded = DocxDocument(io.BytesIO(res.content))
        all_text = "\n".join(p.text for p in reloaded.paragraphs)
        assert "Q1 Findings" in all_text
        assert "cited.pdf" in all_text

    def test_export_rejects_unknown_format(
        self, admin_client: TestClient, project: Project
    ) -> None:
        created = admin_client.post(
            f"/api/projects/{project.id}/reports",
            json={"title": "t"},
        ).json()
        res = admin_client.get(
            f"/api/projects/{project.id}/reports/{created['id']}/export",
            params={"format": "rtf"},
        )
        assert res.status_code == 422

    def test_export_404_for_missing_report(
        self, admin_client: TestClient, project: Project
    ) -> None:
        res = admin_client.get(
            f"/api/projects/{project.id}/reports/{uuid.uuid4()}/export",
            params={"format": "pdf"},
        )
        assert res.status_code == 404

    def test_export_cross_project_404(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
        admin_user,
    ) -> None:
        # Valid report id in A, export URL goes through project B.
        other = Project(id=uuid.uuid4(), name="B", owner_id=admin_user.id)
        db_session.add(other)
        db_session.commit()
        created = admin_client.post(
            f"/api/projects/{project.id}/reports", json={"title": "A"}
        ).json()
        res = admin_client.get(
            f"/api/projects/{other.id}/reports/{created['id']}/export",
            params={"format": "pdf"},
        )
        assert res.status_code == 404

    def test_export_handles_deleted_ref(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        doc = _seed_document(db_session, project, "disappearing.pdf")
        created = admin_client.post(
            f"/api/projects/{project.id}/reports",
            json={
                "title": "stale",
                "asset_refs": [{"kind": "document", "id": str(doc.id)}],
            },
        ).json()
        # Delete the asset AFTER the report saves — simulates an
        # operator archiving a document that a report still
        # references.
        db_session.delete(doc)
        db_session.commit()
        res = admin_client.get(
            f"/api/projects/{project.id}/reports/{created['id']}/export",
            params={"format": "pdf"},
        )
        assert res.status_code == 200
        reader = PdfReader(io.BytesIO(res.content))
        text = "\n".join(p.extract_text() or "" for p in reader.pages)
        assert "[deleted]" in text
