"""Version restore error-path tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.modules.versions import (
    AssetVersionNotFoundError,
    RestoreError,
    create_version,
    restore_datatable_metadata,
)
from backend.tests.unit.admin.version_restore_helpers import make_datatable, make_project

pytestmark = pytest.mark.unit


class TestVersionRestoreErrorPaths:
    def test_missing_version_raises(self, db_session: Session) -> None:
        with pytest.raises(AssetVersionNotFoundError):
            restore_datatable_metadata(db_session, uuid.uuid4())

    def test_corrupted_archived_at_raises(self, db_session: Session, admin_user: User) -> None:
        project = make_project(db_session, admin_user)
        datatable = make_datatable(db_session, project, "bad_ts")
        version = create_version(
            db_session, "datatable", datatable.id, {"archived_at": "NOT_AN_ISO_TIMESTAMP"}
        )
        db_session.commit()

        with pytest.raises(RestoreError, match="ISO-8601"):
            restore_datatable_metadata(db_session, version.id)
