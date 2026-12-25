"""The reclamation sweep for abandoned chunked-upload staging.

Staged parts are storage nobody is pointing at, so the property under
test is that the sweep reclaims exactly the sessions that are finished
or out of time, and never a live one. The branch case is the one worth
pinning: the sweep runs unattended with no branch scope, and a scoped
read there would see only Main's sessions and then treat a branch
upload's parts as garbage.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.db.session import set_session_factory
from backend.core.files.persistence import file_blob_key
from backend.core.files.staged_uploads import staged_part_key
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ops.tasks.retention.upload_sessions import (
    run_scheduled_upload_session_sweep,
)
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.file_upload_sessions import (
    UPLOAD_SESSION_COMPLETED,
    UPLOAD_SESSION_OPEN,
    FileUploadSession,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.object_storage import get_object_storage

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def storage_session_factory(session_factory) -> None:
    """Storage metering opens its own session, as it does under the API.

    The sweep is a scheduler handler rather than a request, so nothing
    else installs the factory for it here.
    """
    set_session_factory(session_factory)


@pytest.fixture(autouse=True)
def active_fixture_tenant(db_session: Session, project: Project) -> None:
    # Exercise real storage admission with a valid tenant identity.
    # The shared project fixture stamps its UUID without inserting a Tenant.
    if db_session.get(Tenant, project.tenant_id) is None:
        db_session.add(
            Tenant(
                id=project.tenant_id,
                name="Upload sweep test tenant",
                slug=f"upload-sweep-{project.tenant_id.hex}",
                status="active",
            )
        )
        db_session.flush()


def _stage(
    session: Session,
    project: Project,
    user: User,
    *,
    status: str = UPLOAD_SESSION_OPEN,
    expires_in: timedelta = timedelta(hours=6),
    branch_id: uuid.UUID | None = None,
) -> FileUploadSession:
    upload = FileUploadSession(
        project_id=project.id,
        project_branch_id=branch_id,
        tenant_id=project.tenant_id,
        filename="bios.mov",
        content_type="video/quicktime",
        size_bytes=8,
        chunk_bytes=4,
        received_bytes=4,
        received_chunks=1,
        status=status,
        expires_at=datetime.now(timezone.utc) + expires_in,
        created_by=user.id,
    )
    session.add(upload)
    session.commit()
    session.refresh(upload)
    get_object_storage().put(
        staged_part_key(project_id=project.id, session_id=upload.id, index=0),
        b"abcd",
        content_type="application/octet-stream",
    )
    return upload


def _part_exists(project: Project, upload_id: uuid.UUID) -> bool:
    return get_object_storage().exists(
        staged_part_key(project_id=project.id, session_id=upload_id, index=0)
    )


class TestUploadSessionSweep:
    def test_immediate_connector_cleanup_preserves_file_on_another_branch(
        self, db_session: Session, project: Project, admin_user: User, session_factory
    ) -> None:
        from backend.core.ingestion.connector_staging_owner import discard_owner

        branch = ProjectBranch(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="file-branch",
            created_by=admin_user.id,
        )
        db_session.add(branch)
        db_session.commit()
        key = file_blob_key(project_id=project.id, file_id=uuid.uuid4())
        upload = FileUploadSession(
            project_id=project.id,
            tenant_id=project.tenant_id,
            filename="game.mov",
            size_bytes=8,
            chunk_bytes=8,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            finalization_context={"connector_staging_key": key},
        )
        db_session.add(upload)
        db_session.commit()
        owner_id = upload.id
        with selected_branch_scope(branch.id):
            db_session.add(
                FileAsset(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    project_branch_id=branch.id,
                    name="game",
                    filename="game.mov",
                    size_bytes=8,
                    blob_key=key,
                )
            )
            db_session.commit()
        storage = get_object_storage()
        storage.put(key, b"12345678", content_type="video/quicktime")
        connector = SimpleNamespace(project_id=project.id, tenant_id=project.tenant_id)

        discard_owner(session_factory, owner_id, connector, key, storage)

        assert storage.exists(key)
        db_session.expire_all()
        assert db_session.get(FileUploadSession, owner_id) is None

    @pytest.mark.parametrize("referenced", [False, True])
    def test_expired_connector_staging_preserves_committed_files(
        self, db_session: Session, project: Project, admin_user: User, referenced: bool
    ) -> None:
        key = file_blob_key(project_id=project.id, file_id=uuid.uuid4())
        upload = FileUploadSession(
            project_id=project.id,
            tenant_id=project.tenant_id,
            filename="game.mov",
            size_bytes=8,
            chunk_bytes=8,
            expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
            finalization_context={"connector_staging_key": key},
            created_by=admin_user.id,
        )
        db_session.add(upload)
        if referenced:
            db_session.add(
                FileAsset(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    name="game",
                    filename="game.mov",
                    size_bytes=8,
                    blob_key=key,
                )
            )
        db_session.commit()
        upload_id = upload.id
        storage = get_object_storage()
        storage.put(key, b"12345678", content_type="video/quicktime")

        result = run_scheduled_upload_session_sweep(db_session)

        assert result.sessions_reclaimed == 1
        assert storage.exists(key) is referenced
        assert db_session.get(FileUploadSession, upload_id) is None

    def test_invalid_connector_staging_key_is_never_deleted(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        upload = FileUploadSession(
            project_id=project.id,
            tenant_id=project.tenant_id,
            filename="game.mov",
            size_bytes=8,
            chunk_bytes=8,
            expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
            finalization_context={"connector_staging_key": "files/another-project/owned.bin"},
            created_by=admin_user.id,
        )
        db_session.add(upload)
        db_session.commit()
        upload_id = upload.id
        assert run_scheduled_upload_session_sweep(db_session).sessions_reclaimed == 0
        assert db_session.get(FileUploadSession, upload_id) is not None

    def test_connector_staging_referenced_on_another_branch_is_preserved(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        branch = ProjectBranch(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="file-branch",
            created_by=admin_user.id,
        )
        db_session.add(branch)
        db_session.commit()
        key = file_blob_key(project_id=project.id, file_id=uuid.uuid4())
        upload = FileUploadSession(
            project_id=project.id,
            tenant_id=project.tenant_id,
            filename="game.mov",
            size_bytes=8,
            chunk_bytes=8,
            expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
            finalization_context={"connector_staging_key": key},
            created_by=admin_user.id,
        )
        db_session.add(upload)
        db_session.commit()
        with selected_branch_scope(branch.id):
            db_session.add(
                FileAsset(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    project_branch_id=branch.id,
                    name="game",
                    filename="game.mov",
                    size_bytes=8,
                    blob_key=key,
                )
            )
            db_session.commit()
        storage = get_object_storage()
        storage.put(key, b"12345678", content_type="video/quicktime")

        assert run_scheduled_upload_session_sweep(db_session).sessions_reclaimed == 1
        assert storage.exists(key)

    def test_interrupted_scanner_allocation_is_reclaimed(
        self, db_session: Session, project: Project, admin_user: User, monkeypatch
    ) -> None:
        key = file_blob_key(project_id=project.id, file_id=uuid.uuid4())
        scan_blob = f"scans/{uuid.uuid4()}"
        upload = FileUploadSession(
            project_id=project.id,
            tenant_id=project.tenant_id,
            filename="game.mov",
            size_bytes=8,
            chunk_bytes=8,
            expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
            finalization_context={"connector_staging_key": key, "scan_blob": scan_blob},
            created_by=admin_user.id,
        )
        db_session.add(upload)
        db_session.commit()
        removed = []
        monkeypatch.setattr("backend.core.security.azure_malware.delete_scan_blob", removed.append)

        assert run_scheduled_upload_session_sweep(db_session).sessions_reclaimed == 1
        assert removed == [scan_blob]

    def test_an_expired_upload_loses_its_parts_and_its_row(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        upload_id = _stage(db_session, project, admin_user, expires_in=timedelta(hours=-1)).id

        result = run_scheduled_upload_session_sweep(db_session)

        assert result.sessions_reclaimed == 1
        assert result.parts_deleted == 1
        assert not _part_exists(project, upload_id)
        assert db_session.get(FileUploadSession, upload_id) is None

    def test_a_live_upload_is_left_alone(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        upload_id = _stage(db_session, project, admin_user).id

        result = run_scheduled_upload_session_sweep(db_session)

        assert result.sessions_reclaimed == 0
        assert _part_exists(project, upload_id)
        assert db_session.get(FileUploadSession, upload_id) is not None

    def test_a_finished_upload_keeps_its_receipt_until_expiry(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        """A polling or reconnecting client can still retrieve the creation receipt."""
        upload_id = _stage(db_session, project, admin_user, status=UPLOAD_SESSION_COMPLETED).id

        result = run_scheduled_upload_session_sweep(db_session)

        assert result.sessions_reclaimed == 0
        assert db_session.get(FileUploadSession, upload_id) is not None
        row = db_session.get(FileUploadSession, upload_id)
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db_session.add(row)
        db_session.commit()
        assert run_scheduled_upload_session_sweep(db_session).sessions_reclaimed == 1
        assert not _part_exists(project, upload_id)

    def test_a_branch_owned_upload_is_reclaimed_from_an_unscoped_sweep(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        branch = ProjectBranch(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="upload-branch",
            created_by=admin_user.id,
        )
        db_session.add(branch)
        db_session.commit()
        db_session.refresh(branch)
        with selected_branch_scope(branch.id):
            upload_id = _stage(
                db_session,
                project,
                admin_user,
                expires_in=timedelta(hours=-1),
                branch_id=branch.id,
            ).id

        result = run_scheduled_upload_session_sweep(db_session)

        assert result.sessions_reclaimed == 1
        assert not _part_exists(project, upload_id)

    def test_a_tick_stops_at_its_part_budget(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        """The scheduler runs tasks serially, so one tick has to end.

        Bounding sessions alone would not do it: a single abandoned
        multi-gigabyte upload holds hundreds of parts, and every delete
        is a blocking round trip.
        """
        from backend.core.ops.tasks.retention import upload_sessions

        monkey = upload_sessions.SWEEP_PART_BUDGET
        try:
            upload_sessions.SWEEP_PART_BUDGET = 1
            for _ in range(3):
                _stage(db_session, project, admin_user, expires_in=timedelta(hours=-1))

            result = run_scheduled_upload_session_sweep(db_session)
        finally:
            upload_sessions.SWEEP_PART_BUDGET = monkey

        assert result.sessions_reclaimed == 1
        assert result.parts_deleted == 1
        assert db_session.query(FileUploadSession).count() == 2

    def test_a_live_branch_upload_survives_an_unscoped_sweep(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        branch = ProjectBranch(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="live-upload-branch",
            created_by=admin_user.id,
        )
        db_session.add(branch)
        db_session.commit()
        db_session.refresh(branch)
        with selected_branch_scope(branch.id):
            upload_id = _stage(db_session, project, admin_user, branch_id=branch.id).id

        result = run_scheduled_upload_session_sweep(db_session)

        assert result.sessions_reclaimed == 0
        assert _part_exists(project, upload_id)
