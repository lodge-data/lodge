"""An app that reloads mid-intake can find the caller's own unfinished upload and run again."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import select

from backend.models.file_upload_sessions import FileUploadSession
from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineTrigger
from backend.models.projects.projects import Project
from backend.tests.api.pipelines.test_app_pipeline_runs import _start, _withhold
from backend.tests.api.pipelines.test_app_pipeline_runs import intake as intake  # noqa: F401
from backend.tests.support.http_fixtures import _token_for

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _open_upload(client, project, filename):
    response = client.post(
        f"/api/projects/{project.id}/files/upload/sessions",
        json={"filename": filename, "content_type": "video/mp4", "size_bytes": 4},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _uploads(client, project):
    return client.get(f"/api/projects/{project.id}/files/upload/sessions")


def _runs(client, project, **params):
    return client.get(f"/api/projects/{project.id}/pipeline-runs", params=params)


def test_unfinished_uploads_list_only_the_callers_open_sessions_newest_first(
    intake, project, admin_user, db_session
):
    client, _, _ = intake
    older = _open_upload(client, project, "first.mp4")
    newer = _open_upload(client, project, "second.mp4")
    cancelled = _open_upload(client, project, "cancelled.mp4")
    assert (
        client.delete(f"/api/projects/{project.id}/files/upload/sessions/{cancelled}").status_code
        == 204
    )

    listed = _uploads(client, project)

    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [newer, older]
    assert listed.json()[0]["filename"] == "second.mp4"
    assert listed.json()[0]["created_at"]
    client.headers["Authorization"] = f"Bearer {_token_for(admin_user)}"
    assert _uploads(client, project).json() == []


def test_expired_uploads_are_not_offered_for_resume(intake, project, db_session):
    client, _, _ = intake
    identifier = _open_upload(client, project, "stale.mp4")
    upload = db_session.get(FileUploadSession, uuid.UUID(identifier))
    upload.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.add(upload)
    db_session.commit()

    assert _uploads(client, project).json() == []


def test_unfinished_uploads_need_upload_permission(intake, project, db_session):
    client, _, _ = intake
    _open_upload(client, project, "kept.mp4")
    _withhold(db_session, ["project.read", "pipeline.run"])

    assert _uploads(client, project).status_code == 404


def test_caller_finds_their_active_run_with_its_inputs_after_a_reload(intake, project, db_session):
    client, definition, _ = intake
    started = _start(client, project, definition, reference="game-401638591")
    assert started.status_code == 202, started.text

    active = _runs(client, project, active="true")

    assert active.status_code == 200, active.text
    assert [row["id"] for row in active.json()] == [started.json()["id"]]
    assert active.json()[0]["inputs"] == {"reference": "game-401638591"}
    assert active.json()[0]["nodes"] == [
        {"name": "records", "status": "pending", "started_at": None, "progress": None}
    ]
    assert "config" not in active.json()[0]
    run = db_session.get(ManagedPipelineRun, uuid.UUID(started.json()["id"]))
    run.status = "succeeded"
    db_session.add(run)
    db_session.commit()
    assert _runs(client, project, active="true").json() == []
    assert [row["id"] for row in _runs(client, project).json()] == [started.json()["id"]]


def test_runs_are_listed_only_for_the_caller_who_started_them(intake, project, admin_user):
    client, definition, _ = intake
    assert _start(client, project, definition).status_code == 202

    client.headers["Authorization"] = f"Bearer {_token_for(admin_user)}"

    assert _runs(client, project).json() == []


def test_runs_from_triggers_not_approved_for_apps_are_not_listed(intake, project, db_session):
    client, definition, _ = intake
    started = _start(client, project, definition)
    private = db_session.exec(
        select(ManagedPipelineTrigger).where(
            ManagedPipelineTrigger.definition_id == uuid.UUID(definition["id"]),
            ManagedPipelineTrigger.trigger_key == "private",
        )
    ).one()
    run = db_session.get(ManagedPipelineRun, uuid.UUID(started.json()["id"]))
    run.trigger_id = private.id
    db_session.add(run)
    db_session.commit()

    assert _runs(client, project).json() == []


def test_run_list_needs_the_run_capability(intake, project, db_session):
    client, definition, _ = intake
    assert _start(client, project, definition).status_code == 202
    _withhold(db_session, ["project.read"])

    assert _runs(client, project).status_code == 404


def test_neither_list_reaches_a_project_in_another_tenant(intake, project, normal_user, db_session):
    client, _, _ = intake
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    foreign = Project(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name="Another tenant",
        description="",
        owner_id=normal_user.id,
    )
    db_session.add(foreign)
    db_session.commit()

    assert _uploads(client, foreign).status_code == 404
    assert _runs(client, foreign).status_code == 404
