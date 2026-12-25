"""Queued seal removals expire when linked video bytes or parent metadata changes."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.assets.edges import EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.file_asset import FileAsset
from backend.models.project_branches import ProjectBranch
from backend.models.video import VideoAsset, VideoWorkspace
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.sealed_removal import (
    list_sealed_requirements,
    run_sealed_removal,
)
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.modules.provenance.mutation_gateway import record_asset_state_write
from backend.tests.integration.misc.test_sealed_requirements import (
    _approve,
    _claim,
    _prepare,
    _withdraw_source,
)
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize(
    "kind,change",
    [
        ("video", "file_key"),
        ("video_workspace", "file_key"),
        ("video", "file_preview"),
        ("video_workspace", "file_preview"),
        ("video_workspace", "video_metadata"),
        ("video", "file_branch"),
        ("video_workspace", "file_branch"),
    ],
)
def test_linked_payload_change_invalidates_queued_video_seal_removal(
    engine, owner_engine, access_fixture, kind, change
):
    f = access_fixture
    _, key, _, second = _prepare(owner_engine, f)
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        file = FileAsset(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Source bytes",
            filename="source.mp4",
            blob_key="source/original.mp4",
            size_bytes=100,
            content_type="video/mp4",
        )
        session.add(file)
        session.flush()
        video = VideoAsset(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Semantic video",
            source_file_id=file.id,
            content_type="video/mp4",
            size_bytes=100,
        )
        session.add(video)
        session.flush()
        workspace = VideoWorkspace(
            project_id=f.project,
            tenant_id=f.tenant,
            name="Reviewed video",
            video_id=video.id,
            transcript_text="Complete transcript",
        )
        session.add(workspace)
        session.flush()
        file_id, video_id, workspace_id = file.id, video.id, workspace.id
        target_id = video_id if kind == "video" else workspace_id
        requirement = intern_requirements(
            session, f.project, AccessRequirements(markings=frozenset({key}))
        )
        session.execute(
            text(
                "SELECT lodge_set_access_contributions(:project,'rule',:source,"
                "jsonb_build_array(jsonb_build_object('target_kind',:kind,"
                "'target_id',CAST(:target AS uuid),"
                "'tuple_id',CAST(:tuple AS uuid))))"
            ),
            {
                "project": f.project,
                "source": source,
                "kind": kind,
                "target": target_id,
                "tuple": requirement,
            },
        )
        session.commit()
    _withdraw_source(owner_engine, f, source)
    if change == "file_branch":
        with Session(owner_engine) as session:
            branch = ProjectBranch(
                project_id=f.project, tenant_id=f.tenant, name="Inherited video source"
            )
            session.add(branch)
            session.commit()
            branch_id = branch.id
        with (
            tenant_scope(f.tenant),
            principal_scope(f.principal),
            selected_branch_scope(branch_id),
            Session(engine) as session,
        ):
            original = session.get(FileAsset, file_id)
            working = ensure_working_copy(
                session, original, resource_kind="file", display_name=original.name
            )
            file_id = working.id
            session.commit()

    def floor():
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            return next(
                item
                for item in list_sealed_requirements(session, f.project)["items"]
                if item["target_kind"] == kind and item["target_id"] == str(target_id)
            )

    initial = floor()
    _approve(engine, f, initial)
    result = _approve(engine, f, initial, second)
    queued = _claim(owner_engine, uuid.UUID(result["work_id"]))
    with Session(owner_engine) as session:
        # The semantic Video/Workspace roots remain untouched for File changes.
        if change in ("file_key", "file_branch"):
            session.execute(
                text("UPDATE files SET blob_key='source/replaced.mp4' WHERE id=:id"),
                {"id": file_id},
            )
        elif change == "file_preview":
            session.execute(
                text("UPDATE files SET preview_text='Changed source payload' WHERE id=:id"),
                {"id": file_id},
            )
        else:
            record_asset_state_write(
                session,
                target_kind=AssetKind.VIDEO,
                target_id=video_id,
                project_id=f.project,
                tenant_id=f.tenant,
                actor_id=uuid.UUID(f.principal.principal_id),
                operation_type="technical_metadata_observed",
                tool_name="video.patch_metadata",
                unit_key="asset:technical_metadata",
                locator={},
                origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
                emitter=EmitterEnvelope(
                    emitter_kind="system", user_id=uuid.UUID(f.principal.principal_id)
                ),
            )
            session.execute(
                text("UPDATE videos SET duration_seconds=42 WHERE id=:id"), {"id": video_id}
            )
        session.commit()
    changed = floor()
    assert changed["version"] > initial["version"] and changed["approvals"] == []
    with Session(owner_engine) as session:
        with pytest.raises(DBAPIError, match="source changed"):
            run_sealed_removal(session, queued, lambda: Session(owner_engine))
        session.rollback()
