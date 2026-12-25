"""Integration tests pinning the project-membership-aware document
access checks. Pre-fix, ``verify_document_access`` only honored
``project.owner_id``, so every direct ProjectMember / group / asset-
permission grant was dead for documents — viewers got 404 on every
read, editors couldn't write, even though the projects.* permission
endpoints accepted their grants.

This test file is the contract between the documents API and the
project-permissions layer: any future regression that re-couples
documents to owner-only access fails one of these tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.permissions.members import add_member

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    """Replace ``tokens.get_redis`` with a fresh fakeredis per test.

    Without it, the cached real-Redis client in
    ``backend.core.auth.tokens._redis`` survives across tests and
    second-test API calls fail with ``Event loop is closed`` once the
    first test's anyio portal tears down. Same hazard as
    ``test_session_controls.py`` — match its fix here so this file is
    runnable on its own."""
    return async_redis


def _seed_doc(db_session: Session, project: Project) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        title="Membership-test doc",
        source_path="/tmp/doc.pdf",
        mime_type="application/pdf",
        project_id=project.id,
        content_hash="h",
        chunk_count=0,
        processing_status="complete",
        kind="text",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


def _auth_headers(user: User) -> dict[str, str]:
    """Mirror the conftest pattern for arbitrary users (not just the
    seeded admin/normal pair)."""
    import backend.core.auth.tokens as tokens

    pair = tokens.issue_token_pair(user)
    return {"Authorization": f"Bearer {pair.access_token}"}


def _make_user(db_session: Session, email: str) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        is_active=True,
        is_admin=False,
        hashed_password="x" * 60,
        auth_provider="local",
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


class TestDocumentAccessRespectsMembership:
    """Pin: a project_member with at least viewer role can READ the
    project's documents; a non-member cannot."""

    def test_viewer_member_can_read(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        # Owner = admin_user (per project fixture). Add a separate
        # non-admin user with ``viewer`` role.
        viewer = _make_user(db_session, email="viewer@team.local")
        add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
        db_session.commit()
        doc = _seed_doc(db_session, project)
        res = client.get(f"/api/documents/{doc.id}", headers=_auth_headers(viewer))
        assert res.status_code == 200, res.text
        assert res.json()["id"] == str(doc.id)

    def test_editor_member_can_read(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        editor = _make_user(db_session, email="editor@team.local")
        add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
        db_session.commit()
        doc = _seed_doc(db_session, project)
        res = client.get(f"/api/documents/{doc.id}", headers=_auth_headers(editor))
        assert res.status_code == 200, res.text

    def test_non_member_gets_404(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        outsider = _make_user(db_session, email="outsider@elsewhere.local")
        doc = _seed_doc(db_session, project)
        res = client.get(f"/api/documents/{doc.id}", headers=_auth_headers(outsider))
        assert res.status_code == 404

    def test_viewer_member_sees_document_in_list(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        # Pre-fix, ``GET /api/documents`` filtered ``Project.owner_id``
        # directly so a viewer-member who could fetch ``/{id}`` got an
        # empty list. The asymmetric fix would silently re-introduce the
        # owner-only behaviour on the list path.
        viewer = _make_user(db_session, email="viewer-list@team.local")
        add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
        db_session.commit()
        doc = _seed_doc(db_session, project)
        res = client.get(
            f"/api/documents?project_id={project.id}",
            headers=_auth_headers(viewer),
        )
        assert res.status_code == 200, res.text
        ids = [row["id"] for row in res.json()]
        assert str(doc.id) in ids

    def test_non_member_list_is_empty(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        # Outsider must not see another tenant's documents in the
        # generic list either.
        outsider = _make_user(db_session, email="outsider-list@elsewhere.local")
        _seed_doc(db_session, project)
        res = client.get("/api/documents", headers=_auth_headers(outsider))
        assert res.status_code == 200, res.text
        assert res.json() == []

    def test_list_hides_archived_by_default(
        self, admin_client: TestClient, db_session: Session, project: Project
    ) -> None:
        active_doc = _seed_doc(db_session, project)
        archived_doc = _seed_doc(db_session, project)
        archived_doc.archived_at = datetime.now(timezone.utc)
        db_session.add(archived_doc)
        db_session.commit()

        res = admin_client.get(f"/api/documents?project_id={project.id}")

        assert res.status_code == 200, res.text
        ids = {row["id"] for row in res.json()}
        assert str(active_doc.id) in ids
        assert str(archived_doc.id) not in ids

    def test_list_can_include_archived_documents(
        self, admin_client: TestClient, db_session: Session, project: Project
    ) -> None:
        archived_doc = _seed_doc(db_session, project)
        archived_doc.archived_at = datetime.now(timezone.utc)
        db_session.add(archived_doc)
        db_session.commit()

        res = admin_client.get(f"/api/documents?project_id={project.id}&include_archived=true")

        assert res.status_code == 200, res.text
        rows = {row["id"]: row for row in res.json()}
        assert str(archived_doc.id) in rows
        assert rows[str(archived_doc.id)]["archived_at"] is not None

    def test_include_archived_does_not_bypass_project_membership(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        outsider = _make_user(db_session, email="outsider-archived@elsewhere.local")
        archived_doc = _seed_doc(db_session, project)
        archived_doc.archived_at = datetime.now(timezone.utc)
        db_session.add(archived_doc)
        db_session.commit()

        res = client.get(
            "/api/documents?include_archived=true",
            headers=_auth_headers(outsider),
        )

        assert res.status_code == 200, res.text
        assert res.json() == []


class TestDocumentOriginalFileAccess:
    def test_get_document_reports_original_blob(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        doc.original_blob_key = f"documents/{project.id}/{doc.id}.bin"
        db_session.add(doc)
        db_session.commit()

        res = admin_client.get(f"/api/documents/{doc.id}")

        assert res.status_code == 200, res.text
        assert res.json()["has_original_blob"] is True

    def test_original_file_serves_stored_pdf_inline(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        backend = LocalFilesystemBackend(tmp_path)
        doc = _seed_doc(db_session, project)
        doc.original_blob_key = f"documents/{project.id}/{doc.id}.bin"
        db_session.add(doc)
        db_session.commit()
        pdf_bytes = b"%PDF-1.7\nstored original\n%%EOF"
        backend.put(doc.original_blob_key, pdf_bytes, content_type="application/pdf")
        monkeypatch.setattr("backend.api.documents.get_object_storage", lambda: backend)

        res = admin_client.get(f"/api/documents/{doc.id}/original")

        assert res.status_code == 200, res.text
        assert res.content == pdf_bytes
        assert res.headers["content-type"].startswith("application/pdf")
        assert res.headers["content-disposition"].startswith("inline;")
        assert res.headers["x-content-type-options"] == "nosniff"

    def test_original_file_missing_blob_returns_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)

        res = admin_client.get(f"/api/documents/{doc.id}/original")

        assert res.status_code == 404

    def test_non_pdf_original_downloads_as_attachment(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        backend = LocalFilesystemBackend(tmp_path)
        doc = _seed_doc(db_session, project)
        doc.mime_type = "text/html"
        doc.original_blob_key = f"documents/{project.id}/{doc.id}.bin"
        db_session.add(doc)
        db_session.commit()
        backend.put(doc.original_blob_key, b"<script>alert(1)</script>", content_type="text/html")
        monkeypatch.setattr("backend.api.documents.get_object_storage", lambda: backend)

        res = admin_client.get(f"/api/documents/{doc.id}/original")

        assert res.status_code == 200, res.text
        assert res.headers["content-disposition"].startswith("attachment;")
        assert res.headers["x-content-type-options"] == "nosniff"

    def test_non_member_cannot_read_original_file(
        self,
        client: TestClient,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        outsider = _make_user(db_session, email="outsider-original@elsewhere.local")
        backend = LocalFilesystemBackend(tmp_path)
        doc = _seed_doc(db_session, project)
        doc.original_blob_key = f"documents/{project.id}/{doc.id}.bin"
        db_session.add(doc)
        db_session.commit()
        backend.put(doc.original_blob_key, b"%PDF-1.7\nsecret\n%%EOF")
        monkeypatch.setattr("backend.api.documents.get_object_storage", lambda: backend)

        res = client.get(f"/api/documents/{doc.id}/original", headers=_auth_headers(outsider))

        assert res.status_code == 404


class TestDocumentWriteRequiresEditor:
    """Pin: viewers can read but cannot write. Editors can write.
    Owners (covered by admin_client) trivially pass."""

    def test_viewer_cannot_delete(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        viewer = _make_user(db_session, email="viewer-write@team.local")
        add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
        db_session.commit()
        doc = _seed_doc(db_session, project)
        res = client.delete(f"/api/documents/{doc.id}", headers=_auth_headers(viewer))
        # 404 (anti-enumeration) on insufficient role, not 403.
        assert res.status_code == 404

    def test_viewer_cannot_update(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        viewer = _make_user(db_session, email="viewer-update@team.local")
        add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
        db_session.commit()
        doc = _seed_doc(db_session, project)
        res = client.put(
            f"/api/documents/{doc.id}",
            headers=_auth_headers(viewer),
            json={"title": "renamed by viewer", "source_path": "/tmp/x.pdf"},
        )
        assert res.status_code == 404

    def test_editor_can_update(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        editor = _make_user(db_session, email="editor-update@team.local")
        add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
        db_session.commit()
        doc = _seed_doc(db_session, project)
        res = client.put(
            f"/api/documents/{doc.id}",
            headers=_auth_headers(editor),
            json={"title": "renamed by editor", "source_path": doc.source_path},
        )
        assert res.status_code == 200, res.text
        assert res.json()["title"] == "renamed by editor"

    def test_editor_can_delete(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        editor = _make_user(db_session, email="editor-delete@team.local")
        add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
        db_session.commit()
        doc = _seed_doc(db_session, project)
        res = client.delete(f"/api/documents/{doc.id}", headers=_auth_headers(editor))
        assert res.status_code == 204


class TestDocumentCreateRequiresEditor:
    """Pin: create_document requires editor-or-better. Owners pass
    via the role-cascade in ``effective_role`` (owner → admin role)."""

    def test_viewer_cannot_create(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        viewer = _make_user(db_session, email="viewer-create@team.local")
        add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
        db_session.commit()
        res = client.post(
            "/api/documents",
            headers=_auth_headers(viewer),
            json={
                "title": "new doc",
                "source_path": "/tmp/x.pdf",
                "mime_type": "application/pdf",
                "project_id": str(project.id),
            },
        )
        assert res.status_code == 404

    def test_editor_can_create(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        editor = _make_user(db_session, email="editor-create@team.local")
        add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
        db_session.commit()
        res = client.post(
            "/api/documents",
            headers=_auth_headers(editor),
            json={
                "title": "new doc",
                "source_path": "/tmp/x.pdf",
                "mime_type": "application/pdf",
                "project_id": str(project.id),
            },
        )
        assert res.status_code == 201, res.text

    def test_create_without_project_id_rejected(
        self, client: TestClient, db_session: Session
    ) -> None:
        # Pin: an authenticated user without a project_id cannot create
        # an orphan document. Pre-fix, the endpoint silently dropped
        # the membership check when project_id was None — any caller
        # could write a row that bypassed every membership grant.
        outsider = _make_user(db_session, email="orphan-create@elsewhere.local")
        res = client.post(
            "/api/documents",
            headers=_auth_headers(outsider),
            json={
                "title": "orphan",
                "source_path": "/tmp/x.pdf",
                "mime_type": "application/pdf",
            },
        )
        assert res.status_code == 400, res.text
        assert "project_id" in res.json().get("detail", "")


def test_original_is_read_under_the_documents_own_project_scope(tmp_path) -> None:
    """A system administrator has no request tenant; the document's scope applies.

    Relying on the ambient tenant made every tenant document's original
    unreadable to them with ``UnscopedAccessError``.
    """
    from backend.api.documents.original import _read_original
    from backend.modules.object_storage import project_storage_scope
    from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

    storage = TenantScopedBackend(LocalFilesystemBackend(tmp_path))
    tenant_id, project_id = uuid.uuid4(), uuid.uuid4()
    doc = Document(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project_id,
        title="thread",
        source_path="thread.txt",
        original_blob_key="documents/original.bin",
    )
    with project_storage_scope(tenant_id, project_id):
        storage.put(doc.original_blob_key, b"alert body", content_type="text/plain")

    assert _read_original(doc, storage, tenant_id) == b"alert body"
