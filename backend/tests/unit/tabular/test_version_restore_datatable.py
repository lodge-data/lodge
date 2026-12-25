"""Datatable restore tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.modules.assets import AssetKind
from backend.modules.versions import (
    RestoreError,
    list_versions,
    restore_datatable_metadata,
    snapshot_datatable,
    snapshot_document,
)
from backend.tests.unit.admin.version_restore_helpers import make_datatable, make_project

pytestmark = pytest.mark.unit


class TestRestoreDatatable:
    def test_metadata_restored(self, db_session: Session, admin_user: User) -> None:
        project = make_project(db_session, admin_user)
        datatable = make_datatable(db_session, project, "one")
        version = snapshot_datatable(db_session, datatable.id, actor_id=admin_user.id)
        db_session.commit()

        datatable.display_name = "Renamed"
        datatable.source_filename = "renamed.csv"
        datatable.status = "archived"
        db_session.add(datatable)
        db_session.commit()

        restored = restore_datatable_metadata(db_session, version.id, actor_id=admin_user.id)
        db_session.commit()
        assert restored.display_name == "Original"
        assert restored.source_filename == "orig.csv"
        assert restored.status == "active"

    def test_pg_table_name_not_touched(self, db_session: Session, admin_user: User) -> None:
        project = make_project(db_session, admin_user)
        datatable = make_datatable(db_session, project, "two")
        original_pg_name = datatable.pg_table_name
        version = snapshot_datatable(db_session, datatable.id, actor_id=admin_user.id)
        db_session.commit()

        restore_datatable_metadata(db_session, version.id, actor_id=admin_user.id)
        db_session.commit()
        db_session.refresh(datatable)
        assert datatable.pg_table_name == original_pg_name

    def test_post_restore_snapshot_captured(self, db_session: Session, admin_user: User) -> None:
        project = make_project(db_session, admin_user)
        datatable = make_datatable(db_session, project, "three")
        version = snapshot_datatable(db_session, datatable.id, actor_id=admin_user.id)
        db_session.commit()

        restore_datatable_metadata(db_session, version.id, actor_id=admin_user.id)
        db_session.commit()

        versions = list_versions(db_session, AssetKind.DATATABLE, datatable.id)
        assert len(versions) == 2
        latest = versions[0]
        assert latest.version_number == 2
        assert latest.label == "restored_from_v1"

    def test_wrong_kind_rejected(self, db_session: Session, admin_user: User) -> None:
        project = make_project(db_session, admin_user)
        doc = Document(
            id=uuid.uuid4(),
            title="Doc",
            source_path="/tmp/x.pdf",
            mime_type="application/pdf",
            project_id=project.id,
            chunk_count=0,
            processing_status="complete",
            kind="text",
        )
        db_session.add(doc)
        db_session.commit()
        doc_version = snapshot_document(db_session, doc.id)
        db_session.commit()

        with pytest.raises(RestoreError, match="not a datatable"):
            restore_datatable_metadata(db_session, doc_version.id)
