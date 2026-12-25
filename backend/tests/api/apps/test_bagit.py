"""Integration tests for the BagIt archival export endpoint."""

from __future__ import annotations

import hashlib
import io
import json
import uuid
import zipfile
from datetime import date

import pytest
from fastapi.testclient import TestClient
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


def _zip_members(content: bytes) -> dict[str, bytes]:
    zf = zipfile.ZipFile(io.BytesIO(content))
    return {name: zf.read(name) for name in zf.namelist()}


class TestExportEndpoint:
    def test_returns_zipped_bagit(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/archive/bagit")
        assert res.status_code == 200
        assert res.headers["content-type"] == "application/zip"
        assert "lodge_bag_Test_Project.zip" in res.headers["content-disposition"]
        # Valid ZIP signature.
        assert res.content[:2] == b"PK"
        members = _zip_members(res.content)
        # Required BagIt tag files all present.
        prefix = "Test_Project/"
        for required in (
            f"{prefix}bagit.txt",
            f"{prefix}bag-info.txt",
            f"{prefix}manifest-sha256.txt",
            f"{prefix}tagmanifest-sha256.txt",
        ):
            assert required in members, f"missing {required}"

    def test_payload_includes_project_metadata(
        self, admin_client: TestClient, project: Project
    ) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/archive/bagit")
        members = _zip_members(res.content)
        project_json = json.loads(members["Test_Project/data/project.json"])
        assert project_json["id"] == str(project.id)
        assert project_json["name"] == "Test Project"

    def test_payload_includes_dmp(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/archive/bagit")
        members = _zip_members(res.content)
        nsf_md = members["Test_Project/data/dmp/nsf.md"].decode("utf-8")
        nih_md = members["Test_Project/data/dmp/nih.md"].decode("utf-8")
        assert "Data Management Plan" in nsf_md
        assert "Data Management and Sharing Plan" in nih_md

    def test_asset_counts_reflect_real_seeded_rows(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        _seed_document(db_session, project, "d1.pdf")
        _seed_document(db_session, project, "d2.pdf")
        res = admin_client.get(f"/api/projects/{project.id}/archive/bagit")
        members = _zip_members(res.content)
        counts = json.loads(members["Test_Project/data/manifest.json"])
        assert counts.get("Documents") == 2

    def test_irb_json_renders_when_present(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        set_irb_metadata(
            db_session,
            project.id,
            IrbMetadata(
                protocol_number="IRB-BAG-1",
                review_type="Expedited",
                approval_date=date(2026, 1, 1),
                expiration_date=date(2027, 1, 1),
                consent_basis="InformedConsent",
            ),
        )
        db_session.commit()
        res = admin_client.get(f"/api/projects/{project.id}/archive/bagit")
        members = _zip_members(res.content)
        irb = json.loads(members["Test_Project/data/irb.json"])
        assert irb["protocol_number"] == "IRB-BAG-1"

    def test_drifted_irb_is_preserved_as_invalid_blob(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        # Archival rule: never silently drop an operator's data.
        # A validation failure moves the row into irb.invalid.json
        # with an annotation so the archive still carries every
        # byte the operator stored.
        project.irb_metadata = {"review_type": "NotARealCategory"}
        db_session.add(project)
        db_session.commit()
        res = admin_client.get(f"/api/projects/{project.id}/archive/bagit")
        members = _zip_members(res.content)
        assert "Test_Project/data/irb.invalid.json" in members
        assert "Test_Project/data/irb.json" not in members


class TestReportPayloadConsistency:
    def test_report_md_matches_json_body_markdown(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        # Archive emits each Report twice (.json with full row,
        # .md with raw body). The two must match byte-for-byte
        # so an archivist re-rendering from either file gets
        # the same source text.
        created = admin_client.post(
            f"/api/projects/{project.id}/reports",
            json={"title": "Audit Log", "body_markdown": "# Alpha\n\nBeta."},
        ).json()
        res = admin_client.get(f"/api/projects/{project.id}/archive/bagit")
        members = _zip_members(res.content)
        json_path = f"Test_Project/data/reports/{created['id']}.json"
        md_path = f"Test_Project/data/reports/{created['id']}.md"
        payload = json.loads(members[json_path])
        assert members[md_path].decode("utf-8") == payload["body_markdown"]


class TestManifestIntegrity:
    def test_every_payload_file_matches_its_manifest_hash(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        _seed_document(db_session, project, "d1.pdf")
        res = admin_client.get(f"/api/projects/{project.id}/archive/bagit")
        members = _zip_members(res.content)
        manifest = (
            members["Test_Project/data/../manifest-sha256.txt"]
            if "Test_Project/data/../manifest-sha256.txt" in members
            else members["Test_Project/manifest-sha256.txt"]
        )
        # Parse manifest and verify every listed file's hash.
        for line in manifest.decode("utf-8").splitlines():
            if not line.strip():
                continue
            hex_hash, rel = line.split("  ", 1)
            # rel is "data/..."; payload is stored at
            # "Test_Project/<rel>".
            actual = hashlib.sha256(members[f"Test_Project/{rel}"]).hexdigest()
            assert actual == hex_hash, f"hash mismatch for {rel}"


class TestSecurityHardening:
    def test_owner_email_never_leaks_into_bag(
        self,
        admin_client: TestClient,
        project: Project,
        admin_user,
    ) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/archive/bagit")
        members = _zip_members(res.content)
        # Admin's display_name defaults to None in the test
        # fixture, so owner_display_name in project.json must be
        # None rather than falling back to admin_user.email.
        for name, content in members.items():
            assert admin_user.email.encode() not in content, f"owner email leaked into {name}"

    def test_filename_safe_for_content_disposition(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user,
    ) -> None:
        # A crafted project name with CRLF + quotes shouldn't
        # end up unescaped in the Content-Disposition header.
        nasty = Project(
            id=uuid.uuid4(),
            name='Bad "\r\nInjected: true" 2026',
            owner_id=admin_user.id,
        )
        db_session.add(nasty)
        db_session.commit()
        res = admin_client.get(f"/api/projects/{nasty.id}/archive/bagit")
        assert res.status_code == 200
        cd = res.headers["content-disposition"]
        assert "\r" not in cd and "\n" not in cd
        assert '"' not in cd[cd.index("filename=") + len('filename="') : cd.rindex('"')]


class TestErrorPaths:
    def test_404_for_missing_project(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/projects/{uuid.uuid4()}/archive/bagit")
        assert res.status_code == 404
