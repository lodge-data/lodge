"""App callers may execute approved inputs without receiving authoring authority."""

import uuid

import pytest

from backend.core.authz.capabilities import PROJECT_CAPABILITIES
from backend.models.pipelines import ManagedPipelineRun
from backend.modules.permissions.members import add_member_with_role_id
from backend.modules.permissions.role_definitions import create_role
from backend.tests.api.apps.test_file_upload_finalization import worker as worker  # noqa: F401
from backend.tests.support.http_fixtures import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def intake(
    admin_client, project, normal_user, admin_user, db_session, monkeypatch, redis_client, request
):
    from backend.api.managed_pipelines import app_runs
    from backend.core.jobs import cancel_flag

    monkeypatch.setattr(cancel_flag, "get_redis", lambda: redis_client)

    offers = []
    monkeypatch.setattr(
        app_runs, "enqueue_managed_pipeline_advance", lambda **kw: offers.append(kw)
    )
    is_video = getattr(request, "param", {}).get("video_picker", False)
    properties = (
        {"video_id": {"type": "string", "x-lodge-picker": "video"}}
        if is_video
        else {"reference": {"type": "string"}}
    )
    test_payload = {"video_id": str(uuid.uuid4())} if is_video else {"reference": "example"}
    nodes = [
        {
            "node_key": "records",
            "node_type": "ontology_query",
            "config": {"entity_types": ["event"]},
        }
    ]
    if getattr(request, "param", {}).get("marker_step"):
        from backend.tests.integration.misc.test_video_markers_runtime import _video

        normal_user.tenant_id = project.tenant_id
        db_session.add(normal_user)
        db_session.commit()
        test_payload = {"video_id": str(_video(db_session, project, normal_user).id)}
        nodes.append(
            {
                "node_key": "markers",
                "node_type": "video_annotations",
                "config": {
                    "video_id": {"$trigger": "video_id"},
                    "start_field": "start",
                    "label": "Event",
                },
                "dependencies": [{"node_key": "records"}],
            }
        )
    response = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Approved intake",
            "nodes": nodes,
            "triggers": [
                {
                    "trigger_key": key,
                    "trigger_type": "webhook",
                    "config": {
                        "payload_schema": {
                            "type": "object",
                            "properties": properties,
                            "required": list(properties),
                        },
                        "test_payload": test_payload,
                        "allow_app_runs": allowed,
                    },
                }
                for key, allowed in (("submit", True), ("private", False))
            ],
        },
    )
    assert response.status_code == 201, response.text
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="run_only",
        name="Run only",
        capabilities=[
            "project.read",
            "pipeline.run",
            "asset.upload",
            "asset.read.metadata",
            "asset.read.content",
        ],
        actor_capabilities=PROJECT_CAPABILITIES,
        created_by=admin_user.id,
    )
    add_member_with_role_id(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role_id=role.id,
        added_by=admin_user.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    admin_client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"
    return admin_client, response.json(), offers


def _start(
    client, project, definition, *, trigger="submit", reference="sample", event="submission"
):
    return client.post(
        f"/api/projects/{project.id}/pipeline-triggers/{definition['id']}/{trigger}/runs",
        json={"payload": {"reference": reference}, "event_id": event},
    )


def _withhold(db_session, capabilities):
    """Leave the intake member's run_only role with just these capabilities."""
    from sqlmodel import select

    from backend.models.access.role_definitions import RoleDefinition

    role = db_session.exec(select(RoleDefinition).where(RoleDefinition.key == "run_only")).one()
    role.capabilities = capabilities
    db_session.add(role)
    db_session.commit()


def test_app_run_is_offered_even_if_the_response_cannot_be_rendered(
    intake, project, db_session, monkeypatch
):
    from fastapi import HTTPException

    from backend.api.managed_pipelines import app_runs

    client, definition, offers = intake

    def unavailable(*_args, **_kwargs):
        raise HTTPException(status_code=503, detail="response unavailable")

    monkeypatch.setattr(app_runs, "_owned_app_run", unavailable)
    response = _start(client, project, definition)
    assert response.status_code == 503
    assert len(offers) == 1
    assert db_session.get(ManagedPipelineRun, offers[0]["run_id"]) is not None


def test_run_only_member_can_start_inspect_cancel_but_cannot_edit(
    intake, project, normal_user, db_session
):
    client, definition, offers = intake
    listed = client.get(f"/api/projects/{project.id}/pipeline-triggers")
    assert listed.status_code == 200, listed.text
    assert [row["trigger_key"] for row in listed.json()] == ["submit"]
    assert "config" not in listed.json()[0]
    started = _start(client, project, definition)
    assert started.status_code == 202, started.text
    identifier = started.json()["id"]
    row = db_session.get(ManagedPipelineRun, uuid.UUID(identifier))
    assert row.actor_id == normal_user.id
    assert len(offers) == 1
    status_url = f"/api/projects/{project.id}/pipeline-runs/{identifier}"
    assert client.get(status_url).json()["nodes"] == [
        {"name": "records", "status": "pending", "started_at": None, "progress": None}
    ]
    assert client.post(status_url + "/cancel").status_code == 202
    assert client.get(status_url).json()["cancel_requested"] is True
    assert (
        client.patch(
            f"/api/admin/pipelines/definitions/{definition['id']}", json={"name": "changed"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/admin/pipelines/definitions/{definition['id']}/runs", json={}
        ).status_code
        == 403
    )


def test_a_running_model_step_reports_its_model_runs_live_progress(
    intake, project, normal_user, db_session
):
    from datetime import datetime, timezone

    from sqlmodel import select

    from backend.models.pipelines import ManagedPipelineRunNode
    from backend.tests.integration.modeling.test_model_run_provider_reconciliation import _seed_run

    client, definition, _offers = intake
    identifier = _start(client, project, definition).json()["id"]
    model_run = _seed_run(db_session, project=project, actor=normal_user, status="running")
    model_run.phase = "runner_running"
    model_run.progress = {"message": "", "percent": 57.5, "runner_phase": "vision"}
    started = datetime(2026, 10, 30, 17, 15, tzinfo=timezone.utc)
    node = db_session.exec(
        select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == uuid.UUID(identifier))
    ).one()
    node.status = "running"
    node.started_at = started
    # The step's own counts are stale until the pipeline next advances.
    node.counts = {"phase": "queued", "model_run_id": str(model_run.id)}
    node.output_assets = [
        {"asset_kind": "model_run", "asset_id": str(model_run.id), "role": "model_prediction_run"}
    ]
    db_session.add_all([model_run, node])
    db_session.commit()

    [step] = client.get(f"/api/projects/{project.id}/pipeline-runs/{identifier}").json()["nodes"]

    assert step["status"] == "running"
    assert step["started_at"].startswith("2026-10-30T17:15:00")
    progress = step["progress"]
    assert {key: progress[key] for key in ("phase", "stage", "percent", "message")} == {
        "phase": "runner_running",
        "stage": "vision",
        "percent": 57.5,
        "message": None,
    }
    assert progress["updated_at"]

    node.status = "succeeded"
    db_session.add(node)
    db_session.commit()
    [done] = client.get(f"/api/projects/{project.id}/pipeline-runs/{identifier}").json()["nodes"]
    assert done["progress"] is None


def test_unapproved_trigger_cannot_be_started_by_identifier(intake, project):
    client, definition, offers = intake
    response = _start(client, project, definition, trigger="private")
    assert response.status_code == 404, response.text
    assert offers == []


def test_retries_reuse_one_run_and_reject_different_inputs(intake, project):
    client, definition, offers = intake
    first = _start(client, project, definition)
    second = _start(client, project, definition)
    assert first.status_code == second.status_code == 202, (first.text, second.text)
    assert first.json()["id"] == second.json()["id"]
    assert len(offers) == 1
    assert _start(client, project, definition, reference="different").status_code == 409


def test_missing_run_capability_cannot_start_or_read_a_run(
    intake, project, normal_user, db_session
):
    client, definition, offers = intake
    started = _start(client, project, definition)
    assert started.status_code == 202, started.text
    _withhold(db_session, ["project.read"])
    assert _start(client, project, definition, event="another").status_code == 404
    assert (
        client.get(f"/api/projects/{project.id}/pipeline-runs/{started.json()['id']}").status_code
        == 404
    )
    assert len(offers) == 1


def test_other_project_and_unknown_fields_are_rejected(intake, project):
    client, definition, offers = intake
    foreign = client.post(
        f"/api/projects/{uuid.uuid4()}/pipeline-triggers/{definition['id']}/submit/runs",
        json={"payload": {"reference": "sample"}},
    )
    assert foreign.status_code == 404
    extra = client.post(
        f"/api/projects/{project.id}/pipeline-triggers/{definition['id']}/submit/runs",
        json={"payload": {"reference": "sample", "unapproved": "value"}},
    )
    assert extra.status_code == 422
    assert offers == []


@pytest.mark.parametrize("intake", [{"video_picker": True}], indirect=True)
def test_upload_only_member_can_add_a_video_but_cannot_edit_shared_assets(intake, project, worker):
    from hashlib import sha256

    from backend.workers.documents import file_upload

    client, definition, offers = intake
    base = f"/api/projects/{project.id}/files/upload/sessions"
    assert client.get(f"/api/projects/{project.id}/files/upload/limits").status_code == 200
    created = client.post(
        base, json={"filename": "intake.mp4", "content_type": "video/mp4", "size_bytes": 4}
    )
    assert created.status_code == 201, created.text
    identifier = created.json()["id"]
    part = client.put(
        base + f"/{identifier}/chunks/0",
        content=b"data",
        headers={
            "Content-Type": "application/octet-stream",
            "X-Lodge-SHA256": sha256(b"data").hexdigest(),
        },
    )
    assert part.status_code == 200, part.text
    finalized = client.post(base + f"/{identifier}/finalize")
    assert finalized.status_code == 202, finalized.text
    assert file_upload.execute_upload(uuid.UUID(identifier)) is False
    receipt = client.get(base + f"/{identifier}").json()["completed_file"]
    promoted = client.post(f"/api/projects/{project.id}/files/{receipt['id']}/promote")
    assert promoted.status_code == 200, promoted.text
    video_id = promoted.json()["assets"][0]["id"]
    started = client.post(
        f"/api/projects/{project.id}/pipeline-triggers/{definition['id']}/submit/runs",
        json={"payload": {"video_id": video_id}},
    )
    assert started.status_code == 202, started.text
    assert len(offers) == 1
    refused = client.post(
        f"/api/projects/{project.id}/library/trash",
        json={"items": [{"type": "video", "id": video_id}]},
    )
    assert refused.status_code == 404, refused.text


def test_another_caller_cannot_read_or_cancel_the_run(intake, project, admin_user):
    client, definition, _ = intake
    response = _start(client, project, definition)
    assert response.status_code == 202, response.text
    client.headers["Authorization"] = f"Bearer {_token_for(admin_user)}"
    url = f"/api/projects/{project.id}/pipeline-runs/{response.json()['id']}"
    assert client.get(url).status_code == 404
    assert client.post(url + "/cancel").status_code == 404


def test_upload_only_member_cannot_promote_someone_elses_file(
    intake, project, admin_user, db_session
):
    from backend.core.files import create_file_asset

    client, _, _ = intake
    source = create_file_asset(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=admin_user.id,
        data=b"shared video",
        filename="shared.mp4",
        content_type="video/mp4",
        name="Shared video",
    )
    db_session.commit()
    response = client.post(f"/api/projects/{project.id}/files/{source.id}/promote")
    assert response.status_code == 404, response.text


def test_cancellation_reports_when_the_flag_cannot_be_saved(intake, project, monkeypatch):
    from backend.api.managed_pipelines import app_runs

    client, definition, _ = intake
    started = _start(client, project, definition)
    assert started.status_code == 202, started.text
    monkeypatch.setattr(app_runs, "set_run_cancel_flag", lambda _: None)
    response = client.post(
        f"/api/projects/{project.id}/pipeline-runs/{started.json()['id']}/cancel"
    )
    assert response.status_code == 503, response.text


@pytest.mark.parametrize("intake", [{"video_picker": True}], indirect=True)
def test_declared_video_picker_refuses_an_unreadable_input(intake, project):
    client, definition, offers = intake
    response = client.post(
        f"/api/projects/{project.id}/pipeline-triggers/{definition['id']}/submit/runs",
        json={"payload": {"video_id": str(uuid.uuid4())}},
    )
    assert response.status_code == 404, response.text
    assert offers == []


def test_app_intake_runs_in_selected_branch_without_crossing_scope(
    intake, project, normal_user, admin_user, db_session
):
    from sqlmodel import select

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.access.role_definitions import RoleDefinition
    from backend.models.project_branches import ProjectBranch

    client, definition, offers = intake
    main_run = _start(client, project, definition)
    assert main_run.status_code == 202, main_run.text
    role = db_session.exec(select(RoleDefinition).where(RoleDefinition.key == "run_only")).one()
    role.capabilities = [*role.capabilities, "branch.read"]
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Isolated intake",
        created_by=admin_user.id,
    )
    db_session.add(role)
    db_session.add(branch)
    db_session.commit()
    client.headers["X-Lodge-Branch-Id"] = str(branch.id)
    path = f"/api/projects/{project.id}/pipeline-runs/"
    assert client.get(path + main_run.json()["id"]).status_code == 404
    listed = client.get(f"/api/projects/{project.id}/pipeline-triggers")
    assert listed.status_code == 200, listed.text
    assert [row["trigger_key"] for row in listed.json()] == ["submit"]
    isolated = _start(client, project, definition)
    assert isolated.status_code == 202, isolated.text
    assert isolated.json()["id"] != main_run.json()["id"]
    with selected_branch_scope(branch.id):
        branch_run = db_session.get(ManagedPipelineRun, uuid.UUID(isolated.json()["id"]))
        assert branch_run.project_branch_id == branch.id
        assert branch_run.actor_id == normal_user.id
    assert _start(client, project, definition).json()["id"] == isolated.json()["id"]
    assert _start(client, project, definition, reference="different").status_code == 409
    assert client.get(path + isolated.json()["id"]).status_code == 200
    assert [row["id"] for row in client.get(path[:-1]).json()] == [isolated.json()["id"]]
    client.headers["Authorization"] = f"Bearer {_token_for(admin_user)}"
    assert client.get(path + isolated.json()["id"]).status_code == 404
    assert client.post(path + isolated.json()["id"] + "/cancel").status_code == 404
    client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"
    sibling = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Another intake",
        created_by=admin_user.id,
    )
    db_session.add(sibling)
    db_session.commit()
    client.headers["X-Lodge-Branch-Id"] = str(sibling.id)
    assert client.get(path + isolated.json()["id"]).status_code == 404
    sibling_run = _start(client, project, definition)
    assert sibling_run.status_code == 202, sibling_run.text
    assert sibling_run.json()["id"] not in {main_run.json()["id"], isolated.json()["id"]}
    del client.headers["X-Lodge-Branch-Id"]
    assert client.get(path + isolated.json()["id"]).status_code == 404
    retried = _start(client, project, definition)
    assert retried.status_code == 202, retried.text
    assert retried.json()["id"] == main_run.json()["id"]
    assert len(offers) == 3
    assert offers[0]["project_branch_id"] is None
    assert offers[1]["project_branch_id"] == branch.id
    assert offers[2]["project_branch_id"] == sibling.id


def test_app_intake_uses_branch_pipeline_working_copy(
    intake, project, normal_user, admin_user, db_session
):
    from sqlmodel import select

    from backend.models.access.role_definitions import RoleDefinition
    from backend.models.project_branches import ProjectBranch

    client, definition, _ = intake
    role = db_session.exec(select(RoleDefinition).where(RoleDefinition.key == "run_only")).one()
    role.capabilities = [*role.capabilities, "branch.read"]
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Pipeline working copy",
        created_by=admin_user.id,
    )
    db_session.add_all([role, branch])
    db_session.commit()
    client.headers["X-Lodge-Branch-Id"] = str(branch.id)
    client.headers["Authorization"] = f"Bearer {_token_for(admin_user)}"
    updated = client.patch(
        f"/api/admin/pipelines/definitions/{definition['id']}",
        json={"name": "Branch intake"},
    )
    assert updated.status_code == 200, updated.text
    client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"
    listed = client.get(f"/api/projects/{project.id}/pipeline-triggers")
    assert listed.status_code == 200, listed.text
    assert [row["name"] for row in listed.json()] == ["Branch intake"]
    started = _start(client, project, definition)
    assert started.status_code == 202, started.text
