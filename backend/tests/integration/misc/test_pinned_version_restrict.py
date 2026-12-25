"""Pin: deleting an ``AssetVersion`` that a publication anchors to is
refused at the database layer with an integrity error.

The original FK was ``ON DELETE SET NULL`` so a version delete would
silently un-pin every publication referencing it. That violates the
citation contract — a reader following a DOI to "Version 3, retrieved
2026-04-19" gets back a publication with no version pin and no audit
trail of the change. Migration 0089 tightens the constraint to
``RESTRICT``; this test fails on regression to either ``SET NULL``
(silent un-pin) or ``CASCADE`` (silent publication deletion)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.versions import AssetVersion
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def _seed_version(db_session: Session, *, project: Project) -> AssetVersion:
    workspace = DocumentWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Pinned",
        created_by=project.owner_id,
    )
    db_session.add(workspace)
    db_session.flush()
    version = AssetVersion(
        id=uuid.uuid4(),
        asset_kind="document_workspace",
        tenant_id=project.tenant_id,
        asset_id=workspace.id,
        version_number=1,
        snapshot={"shape": "test"},
        label="v1",
    )
    db_session.add(version)
    db_session.commit()
    db_session.refresh(version)
    return version


def _seed_publication(
    db_session: Session,
    *,
    project: Project,
    user: User,
    pinned_version_id: uuid.UUID,
) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=uuid.uuid4(),
        source_name_at_publish="snapshot-under-test",
        published_by=user.id,
        visibility="org",
        label="Pinned-version regression test",
        payload={"shape": "test"},
        pinned_asset_version_id=pinned_version_id,
        pinned_asset_kind="document_workspace",
    )
    db_session.add(pub)
    db_session.commit()
    db_session.refresh(pub)
    return pub


class TestPinnedVersionRestrictsDelete:
    def test_deleting_pinned_version_raises_integrity_error(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        version = _seed_version(db_session, project=project)
        pub = _seed_publication(
            db_session, project=project, user=admin_user, pinned_version_id=version.id
        )
        # The constraint refuses the delete instead of cascading SET NULL
        # onto the publication's pin column.
        db_session.delete(version)
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()
        # Pin must survive the rolled-back delete attempt — a regression
        # to SET NULL via trigger or deferred FK could raise
        # IntegrityError above (a different cause) while still nulling
        # the pin. Re-fetch and assert the column is intact.
        db_session.expire(pub)
        db_session.refresh(pub)
        assert pub.pinned_asset_version_id == version.id

    def test_unpinned_version_can_still_be_deleted(
        self, db_session: Session, project: Project
    ) -> None:
        # Sanity check: RESTRICT only fires when the FK is referenced.
        # An orphan version (no publication points at it) deletes
        # cleanly. Catches a regression that turned RESTRICT into a
        # universal block.
        version = _seed_version(db_session, project=project)
        version_id = version.id
        db_session.delete(version)
        db_session.commit()
        assert db_session.get(AssetVersion, version_id) is None

    def test_publication_unpinned_first_then_version_deletes(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # The operator-recovery path: clear the pin on the publication
        # first, then delete the version. RESTRICT must let this
        # succeed — otherwise the only way out is to drop the
        # publication too.
        version = _seed_version(db_session, project=project)
        pub = _seed_publication(
            db_session, project=project, user=admin_user, pinned_version_id=version.id
        )
        pub.pinned_asset_version_id = None
        pub.pinned_asset_kind = None
        db_session.add(pub)
        db_session.commit()

        version_id = version.id
        db_session.delete(version)
        db_session.commit()
        assert db_session.get(AssetVersion, version_id) is None
