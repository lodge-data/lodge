"""Integration tests for the NIH DMSP endpoint."""

from __future__ import annotations

import io
import uuid
from datetime import date

import pytest
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.projects.projects import IrbMetadata, Project
from backend.modules.compliance import set_irb_metadata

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


class TestMarkdownExport:
    def test_default_format_is_markdown(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nih")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/markdown")
        assert "Data Management and Sharing Plan" in res.text
        assert "## Element 1: Data Type" in res.text
        assert "## Element 6: Oversight" in res.text

    def test_filename_uses_project_name(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nih")
        assert "NIH_DMSP_Test_Project.md" in res.headers["content-disposition"]


class TestPdfExport:
    def test_pdf_export_round_trips(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nih", params={"format": "pdf"})
        assert res.status_code == 200
        assert res.headers["content-type"] == "application/pdf"
        assert "NIH_DMSP_Test_Project.pdf" in res.headers["content-disposition"]
        assert res.content.startswith(b"%PDF-")
        reader = PdfReader(io.BytesIO(res.content))
        text = "\n".join(p.extract_text() or "" for p in reader.pages)
        assert "Data Management and Sharing Plan" in text
        assert "Element 1" in text


class TestDocxExport:
    def test_docx_export_round_trips(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nih", params={"format": "docx"})
        assert res.status_code == 200
        assert (
            res.headers["content-type"]
            == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        reloaded = DocxDocument(io.BytesIO(res.content))
        all_text = "\n".join(p.text for p in reloaded.paragraphs)
        assert "Data Management and Sharing Plan" in all_text
        assert "Element 1: Data Type" in all_text


class TestEnrichment:
    def test_includes_asset_counts(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        _seed_document(db_session, project, "d1.pdf")
        _seed_document(db_session, project, "d2.pdf")
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nih")
        assert "**Documents** — 2" in res.text

    def test_includes_irb_metadata(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        set_irb_metadata(
            db_session,
            project.id,
            IrbMetadata(
                protocol_number="IRB-NIH-042",
                review_type="FullBoard",
                institution="Grantee U",
                approval_date=date(2026, 1, 1),
                expiration_date=date(2027, 1, 1),
                consent_basis="InformedConsent",
            ),
        )
        db_session.commit()
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nih")
        assert "**IRB-NIH-042**" in res.text
        assert "FullBoard" in res.text


class TestSecurityHardening:
    def test_drifted_irb_blob_does_not_500(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Same regression guard as the NSF endpoint — the shared
        # gather_dmp_context must degrade on an unvalidatable IRB
        # blob rather than 500ing either agency's export.
        project.irb_metadata = {"review_type": "NotARealCategory"}
        db_session.add(project)
        db_session.commit()
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nih")
        assert res.status_code == 200
        assert "Describe whether the project involves human" in res.text

    def test_owner_email_never_leaks(
        self,
        admin_client: TestClient,
        project: Project,
        admin_user,
    ) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nih")
        assert res.status_code == 200
        assert admin_user.email not in res.text


class TestErrorPaths:
    def test_404_for_missing_project(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/projects/{uuid.uuid4()}/dmp/nih")
        assert res.status_code == 404

    def test_unknown_format_rejected(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(
            f"/api/projects/{project.id}/dmp/nih",
            params={"format": "rtf"},
        )
        assert res.status_code == 422
