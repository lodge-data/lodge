"""Integration tests for the NSF DMP endpoint."""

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
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nsf")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/markdown")
        assert "Data Management Plan" in res.text
        assert "## 1. Types of Data Produced" in res.text

    def test_explicit_md_format(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nsf", params={"format": "md"})
        assert res.status_code == 200
        assert "## 5. Plans for Archiving and Preservation" in res.text

    def test_filename_uses_project_name(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nsf")
        assert "NSF_DMP_Test_Project.md" in res.headers["content-disposition"]


class TestPdfExport:
    def test_pdf_export_round_trips(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nsf", params={"format": "pdf"})
        assert res.status_code == 200
        assert res.headers["content-type"] == "application/pdf"
        assert "NSF_DMP_Test_Project.pdf" in res.headers["content-disposition"]
        assert res.content.startswith(b"%PDF-")
        reader = PdfReader(io.BytesIO(res.content))
        text = "\n".join(p.extract_text() or "" for p in reader.pages)
        assert "Data Management Plan" in text
        assert "Types of Data Produced" in text


class TestDocxExport:
    def test_docx_export_round_trips(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nsf", params={"format": "docx"})
        assert res.status_code == 200
        assert (
            res.headers["content-type"]
            == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        reloaded = DocxDocument(io.BytesIO(res.content))
        all_text = "\n".join(p.text for p in reloaded.paragraphs)
        assert "Data Management Plan" in all_text
        assert "Types of Data Produced" in all_text


class TestEnrichmentFromProject:
    def test_includes_asset_counts(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        _seed_document(db_session, project, "doc1.pdf")
        _seed_document(db_session, project, "doc2.pdf")
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nsf")
        # The enumeration uses "**Documents** — 2" formatting.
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
                protocol_number="IRB-2026-007",
                review_type="FullBoard",
                institution="Univ Example",
                approval_date=date(2026, 1, 1),
                expiration_date=date(2027, 1, 1),
                consent_basis="InformedConsent",
            ),
        )
        db_session.commit()
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nsf")
        assert "**IRB-2026-007**" in res.text
        assert "FullBoard" in res.text
        assert "Univ Example" in res.text
        assert "**2027-01-01**" in res.text


class TestSecurityHardening:
    def test_drifted_irb_blob_does_not_500(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Hand-set an unvalidatable irb_metadata blob (e.g. an
        # enum value the current schema doesn't accept). The DMP
        # endpoint must degrade gracefully, not 500.
        project.irb_metadata = {"review_type": "NotARealCategory"}
        db_session.add(project)
        db_session.commit()
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nsf")
        assert res.status_code == 200
        # Renders the standard "describe whether the project
        # involves human subjects" placeholder rather than the
        # IRB-rendered prose.
        assert "Describe whether the project involves human subjects" in res.text

    def test_owner_email_never_leaks_into_dmp(
        self,
        admin_client: TestClient,
        project: Project,
        admin_user,
    ) -> None:
        # The fixture admin_user has email="admin@lodge.local".
        # That string must not appear in the DMP body even though
        # the admin owns the project — the renderer falls back to
        # omitting the PI line if display_name is blank, never to
        # the email.
        res = admin_client.get(f"/api/projects/{project.id}/dmp/nsf")
        assert res.status_code == 200
        assert admin_user.email not in res.text


class TestErrorPaths:
    def test_404_for_missing_project_owner_match(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/projects/{uuid.uuid4()}/dmp/nsf")
        # verify_project_access translates "no matching project the
        # caller can read" to 404, regardless of whether the row
        # truly doesn't exist or just isn't theirs.
        assert res.status_code == 404

    def test_unknown_format_rejected(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(
            f"/api/projects/{project.id}/dmp/nsf",
            params={"format": "rtf"},
        )
        assert res.status_code == 422
