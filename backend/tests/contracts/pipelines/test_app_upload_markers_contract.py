"""Approved intake places markers on an upload without broadening its reviewer."""

import uuid

import pytest
from sqlmodel import select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.role_definitions import RoleDefinition
from backend.models.base import utcnow
from backend.models.pipelines import (
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineTrigger,
)
from backend.modules.managed_pipelines import video_markers_runtime as runtime
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.tests.api.pipelines.test_app_pipeline_runs import intake as intake  # noqa: F401
from backend.tests.integration.misc.test_video_markers_runtime import _markers, _video

pytestmark = [pytest.mark.integration, pytest.mark.contract]


@pytest.fixture
def marker_intake(intake, project, normal_user, db_session):
    client, definition, _ = intake
    video = _video(db_session, project, normal_user)
    response = client.post(
        f"/api/projects/{project.id}/pipeline-triggers/{definition['id']}/submit/runs",
        json={"payload": {"video_id": str(video.id)}},
    )
    assert response.status_code == 202, response.text
    nodes = db_session.exec(
        select(ManagedPipelineRunNode).where(
            ManagedPipelineRunNode.run_id == uuid.UUID(response.json()["id"])
        )
    ).all()
    return client, video, {n.node_key: n for n in nodes}


def _dispatch(db_session, project, user, video, nodes, monkeypatch):
    monkeypatch.setattr(
        runtime,
        "upstream_output_rows",
        lambda *args, **kwargs: [{"start": 12.5}],
    )
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        runtime.dispatch_video_markers_node(
            db_session,
            project=project,
            definition_node=ExecutionNode(
                node_key="markers",
                node_type="video_annotations",
                config={"video_id": str(video.id), "label": "Event", "start_field": "start"},
                dependencies=[{"node_key": "records"}],
                enabled=True,
            ),
            run_node=nodes["markers"],
            run_nodes=nodes,
            actor_id=user.id,
            now=utcnow(),
        )
        db_session.commit()


@pytest.mark.parametrize("intake", [{"video_picker": True, "marker_step": True}], indirect=True)
def test_real_marker_dispatch_succeeds_without_shared_edit_authority(
    marker_intake, db_session, project, normal_user, monkeypatch
):
    client, video, nodes = marker_intake
    _dispatch(db_session, project, normal_user, video, nodes, monkeypatch)
    workspace_id = uuid.UUID(nodes["markers"].output_assets[0]["asset_id"])
    assert _markers(db_session, workspace_id)[0]["start_seconds"] == 12.5
    assert nodes["markers"].status == "succeeded"
    response = client.patch(f"/api/video-workspaces/{workspace_id}", json={"annotations": []})
    assert response.status_code == 404, response.text
    # The same approved step can replace its markers in the existing workspace.
    _dispatch(db_session, project, normal_user, video, nodes, monkeypatch)
    assert len(_markers(db_session, workspace_id)) == 1


@pytest.mark.parametrize(
    "fault", ["other_video", "other_source", "revoked_trigger", "revoked_run", "wrong_node"]
)
@pytest.mark.parametrize("intake", [{"video_picker": True, "marker_step": True}], indirect=True)
def test_upload_marker_authority_is_confined_to_approved_owned_intake(
    fault, marker_intake, db_session, project, normal_user, admin_user, monkeypatch
):
    _, video, nodes = marker_intake
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        if fault == "other_video":
            video = _video(db_session, project, admin_user)
        elif fault == "other_source":
            from backend.models.file_asset import FileAsset

            source = db_session.get(FileAsset, video.source_file_id)
            source.created_by = admin_user.id
            db_session.add(source)
        elif fault == "revoked_trigger":
            trigger = db_session.exec(
                select(ManagedPipelineTrigger).where(
                    ManagedPipelineTrigger.definition_id == nodes["markers"].definition_id,
                    ManagedPipelineTrigger.trigger_key == "submit",
                )
            ).one()
            trigger.config = {**trigger.config, "allow_app_runs": False}
            db_session.add(trigger)
        elif fault == "revoked_run":
            role = db_session.exec(
                select(RoleDefinition).where(RoleDefinition.key == "run_only")
            ).one()
            role.capabilities = [c for c in role.capabilities if c != "pipeline.run"]
            db_session.add(role)
        else:
            nodes = {**nodes, "markers": nodes["records"]}
        db_session.commit()
    with pytest.raises(ManagedPipelineValidationError, match="may not edit videos"):
        _dispatch(db_session, project, normal_user, video, nodes, monkeypatch)
    db_session.rollback()


@pytest.mark.parametrize("intake", [{"video_picker": True, "marker_step": True}], indirect=True)
def test_branch_owned_run_cannot_use_main_upload_marker_authority(
    marker_intake, db_session, project, normal_user, monkeypatch
):
    _, video, nodes = marker_intake
    run = db_session.get(ManagedPipelineRun, nodes["markers"].run_id)
    branch_run = run.model_copy(update={"project_branch_id": uuid.uuid4()})
    original_get = db_session.get

    def get_with_branch_run(model, identifier, *args, **kwargs):
        if model is ManagedPipelineRun and identifier == run.id:
            return branch_run
        return original_get(model, identifier, *args, **kwargs)

    monkeypatch.setattr(db_session, "get", get_with_branch_run)
    with pytest.raises(ManagedPipelineValidationError, match="may not edit videos"):
        _dispatch(db_session, project, normal_user, video, nodes, monkeypatch)
    db_session.rollback()


@pytest.mark.parametrize("properties", [(), ("annotations_json",)])
@pytest.mark.parametrize("intake", [{"video_picker": True, "marker_step": True}], indirect=True)
def test_intake_markers_honor_real_workspace_write_restrictions(
    properties, marker_intake, db_session, project, normal_user, monkeypatch
):
    from backend.models.video import VideoWorkspace
    from backend.modules.assets import AssetKind
    from backend.tests.api.access.test_data_access_operation_writes import _clearance, _restriction

    client, video, nodes = marker_intake
    _dispatch(db_session, project, normal_user, video, nodes, monkeypatch)
    workspace = db_session.get(
        VideoWorkspace, uuid.UUID(nodes["markers"].output_assets[0]["asset_id"])
    )
    key, source = _restriction(
        db_session, project, workspace, properties, kind=AssetKind.VIDEO_WORKSPACE
    )
    assert client.get(f"/api/video-workspaces/{workspace.id}").status_code == 200
    with pytest.raises(ManagedPipelineValidationError, match="markers are restricted"):
        _dispatch(db_session, project, normal_user, video, nodes, monkeypatch)
    _clearance(db_session, project, normal_user, key, source)
    _dispatch(db_session, project, normal_user, video, nodes, monkeypatch)
    assert len(_markers(db_session, workspace.id)) == 1
