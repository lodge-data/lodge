"""Document restore tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.modules.versions import (
    restore_document_metadata,
    snapshot_document,
)
from backend.tests.unit.admin.version_restore_helpers import make_project

pytestmark = pytest.mark.unit


class TestRestoreDocument:
    def test_metadata_restored(self, db_session: Session, admin_user: User) -> None:
        project = make_project(db_session, admin_user)
        doc = Document(
            id=uuid.uuid4(),
            title="Original title",
            source_path="/tmp/orig.pdf",
            mime_type="application/pdf",
            project_id=project.id,
            content_hash="h1",
            chunk_count=0,
            processing_status="complete",
            kind="text",
        )
        db_session.add(doc)
        db_session.commit()
        version = snapshot_document(db_session, doc.id)
        db_session.commit()

        doc.title = "Renamed title"
        doc.source_path = "/tmp/renamed.pdf"
        db_session.add(doc)
        db_session.commit()

        restored = restore_document_metadata(db_session, version.id, actor_id=admin_user.id)
        db_session.commit()
        assert restored.title == "Original title"
        assert restored.source_path == "/tmp/orig.pdf"

    def test_structural_fields_not_touched(self, db_session: Session, admin_user: User) -> None:
        project = make_project(db_session, admin_user)
        doc = Document(
            id=uuid.uuid4(),
            title="T",
            source_path="/tmp/t.pdf",
            mime_type="application/pdf",
            project_id=project.id,
            content_hash="h",
            chunk_count=0,
            processing_status="pending",
            kind="text",
        )
        db_session.add(doc)
        db_session.commit()
        version = snapshot_document(db_session, doc.id)
        db_session.commit()

        doc.chunk_count = 42
        doc.processing_status = "complete"
        db_session.add(doc)
        db_session.commit()

        restore_document_metadata(db_session, version.id, actor_id=admin_user.id)
        db_session.commit()
        db_session.refresh(doc)
        assert doc.chunk_count == 42
        assert doc.processing_status == "complete"

    def test_archived_at_restored_to_none(self, db_session: Session, admin_user: User) -> None:
        project = make_project(db_session, admin_user)
        doc = Document(
            id=uuid.uuid4(),
            title="Arch",
            source_path="/tmp/a.pdf",
            mime_type="application/pdf",
            project_id=project.id,
            chunk_count=0,
            processing_status="complete",
            kind="text",
        )
        db_session.add(doc)
        db_session.commit()
        version = snapshot_document(db_session, doc.id)
        db_session.commit()

        doc.archived_at = datetime.now(timezone.utc)
        db_session.add(doc)
        db_session.commit()

        restore_document_metadata(db_session, version.id, actor_id=admin_user.id)
        db_session.commit()
        db_session.refresh(doc)
        assert doc.archived_at is None
