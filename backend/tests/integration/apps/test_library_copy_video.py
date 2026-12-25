"""Nested video copies retain source restrictions on every independently readable target."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.library_transfers import LibraryTransfer, LibraryTransferEntry
from backend.models.base import utcnow
from backend.models.file_asset import FileAsset
from backend.models.video import VideoAsset, VideoWorkspace
from backend.modules.assets import AssetKind
from backend.modules.library import operations
from backend.modules.library.transfers import blob_stream, copy_video
from backend.modules.library.transfers.control import PlannedEntry, TransferControl
from backend.modules.library.transfers.copy_run import copy_entry
from backend.modules.library.transfers.copy_video import _retain_dependency
from backend.modules.object_storage import transaction_writes
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.permissions.data_access.contributions import (
    Contribution,
    replace_source_contributions,
)
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("workspace", [False, True])
def test_video_copy_owns_full_backing_bytes_and_all_nested_retained_floors(
    monkeypatch, tmp_path, engine, owner_engine, access_fixture, workspace
):
    f = access_fixture
    kind = AssetKind.VIDEO_WORKSPACE if workspace else AssetKind.VIDEO
    job, lease, policy, grant = (uuid.uuid4() for _ in range(4))
    user = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    storage = LocalFilesystemBackend(tmp_path)
    for module in (blob_stream, transaction_writes):
        monkeypatch.setattr(module, "get_object_storage", lambda: storage)
    content = bytes(range(256)) * 10000
    transcript = "Complete transcript " * 30000
    storage.put("source/video", content)
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        root = operations.project_root(session, f.project)
        file = FileAsset(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Original bytes",
            filename="full.mp4",
            blob_key="source/video",
            size_bytes=len(content),
            content_type="video/mp4",
        )
        session.add(file)
        unrelated_file = FileAsset(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Unrelated visible file",
            filename="unrelated.mp4",
            blob_key="source/video",
            size_bytes=len(content),
            content_type="video/mp4",
        )
        session.add(unrelated_file)
        session.flush()
        video = VideoAsset(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Video",
            source_file_id=file.id,
            content_type="video/mp4",
            size_bytes=len(content),
            duration_seconds=42,
            width=640,
            height=480,
        )
        session.add(video)
        session.flush()
        source = video
        if workspace:
            source = VideoWorkspace(
                project_id=f.project,
                tenant_id=f.tenant,
                video_id=video.id,
                name="Observed video",
                transcript_text=transcript,
                annotations_json=[
                    {
                        "id": str(uuid.uuid4()),
                        "label": "Full observation",
                        "note": transcript,
                        "start_seconds": 0,
                        "source": "pipeline:old:step",
                    }
                ],
                settings_json={"position": 12},
            )
            session.add(source)
            session.flush()
        source_id = source.id
        replace_source_contributions(
            session,
            f.project,
            source_kind="direct",
            source_id=policy,
            contributions=[
                Contribution(
                    kind,
                    source_id,
                    AccessRequirements(
                        scopes=frozenset([ScopeRequirement(f.dimension, frozenset([f.first]))])
                    ),
                )
            ],
        )
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=grant,
            key_ids=[f.first],
        )
        session.add(
            LibraryTransfer(
                id=job,
                project_id=f.project,
                tenant_id=f.tenant,
                principal_kind="user",
                principal_id=user.user_id,
                state="running",
                plan_ready=True,
                total=1,
                request={
                    "operation": "copy",
                    "items": [{"type": kind.value, "id": str(source_id)}],
                },
                lease_token=lease,
                lease_until=utcnow() + timedelta(minutes=5),
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        session.flush()
        session.add(
            LibraryTransferEntry(
                job_id=job,
                ordinal=0,
                source_type=kind.value,
                source_id=source_id,
                name="Source video",
                relative_path="Source video",
            )
        )
        original_video_id, original_file_id = video.id, file.id
        unrelated_file_id = unrelated_file.id
        session.commit()
    try:

        def record_dependency(
            session,
            project,
            actor,
            transfer,
            token,
            root_kind,
            source_root,
            target_root,
            dep_kind,
            dep_source,
            dep_target,
            labels,
        ):
            # Test the relationship guard while the real copy remains pending;
            # a completed-job refusal would not prove this boundary.
            if dep_kind == AssetKind.FILE:
                with pytest.raises(DBAPIError) as refused, session.begin_nested():
                    _retain_dependency(
                        session,
                        project,
                        actor,
                        transfer,
                        token,
                        root_kind,
                        source_root,
                        target_root,
                        dep_kind,
                        unrelated_file_id,
                        dep_target,
                        labels,
                    )
                assert "Invalid dependent copy relationship" in str(refused.value)
            _retain_dependency(
                session,
                project,
                actor,
                transfer,
                token,
                root_kind,
                source_root,
                target_root,
                dep_kind,
                dep_source,
                dep_target,
                labels,
            )

        monkeypatch.setattr(copy_video, "_retain_dependency", record_dependency)
        control = TransferControl(job, lease)
        monkeypatch.setattr(control, "checkpoint", lambda **kwargs: None)
        with (
            tenant_scope(f.tenant),
            principal_scope(f.principal),
            library_folder_scope(root),
            Session(engine) as session,
        ):
            target = copy_entry(
                session,
                f.project,
                user,
                PlannedEntry(0, kind.value, source_id, None, None, "Source video", "Source video"),
                root,
                control,
            )
            if workspace:
                copied_workspace = session.get(VideoWorkspace, target.id)
                assert copied_workspace.transcript_text == transcript
                assert copied_workspace.annotations_json[0]["note"] == transcript
                assert copied_workspace.annotations_json[0]["source"] is None
                assert copied_workspace.settings_json == {"position": 12}
                copied_video = session.get(VideoAsset, copied_workspace.video_id)
            else:
                copied_video = session.get(VideoAsset, target.id)
            copied_file = session.get(FileAsset, copied_video.source_file_id)
            assert copied_video.id != original_video_id and copied_file.id != original_file_id
            assert copied_file.blob_key != "source/video"
            assert storage.get(copied_file.blob_key) == content
            target_video_id, target_file_id = copied_video.id, copied_file.id
            session.rollback()
        with Session(owner_engine) as session:
            replace_source_contributions(
                session, f.project, source_kind="direct", source_id=policy, contributions=[]
            )
            replace_principal_grants(
                session, f.project, f.principal, source_kind="direct", source_id=grant, key_ids=[]
            )
            session.commit()
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            assert session.get(VideoAsset, original_video_id) is not None
            assert session.get(FileAsset, original_file_id) is not None
            assert session.get(VideoAsset, target_video_id) is None
            assert session.get(FileAsset, target_file_id) is None
            if workspace:
                assert session.get(VideoWorkspace, target.id) is None
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM domain_events WHERE actor_id=CAST(:actor AS uuid)"),
                {"actor": user.user_id},
            )
            connection.execute(
                text("DELETE FROM asset_edges WHERE created_by=CAST(:actor AS uuid)"),
                {"actor": user.user_id},
            )
            connection.execute(text("DELETE FROM projects WHERE id=:id"), {"id": f.project})
