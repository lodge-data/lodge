"""A pipeline shows where its outputs land and accepts only a shared project folder."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.library_context import get_library_folder
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.transforms.execution.sql import TransformResult
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.transforms import Transform, TransformKind
from backend.modules.managed_pipelines import advance_pipeline_run

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_DEFINITIONS = "/api/admin/pipelines/definitions"


def _library(project: Project) -> str:
    return f"/api/projects/{project.id}/library"


def _folder(client: TestClient, project: Project, parent: str, name: str) -> str:
    created = client.post(f"{_library(project)}/folders", json={"parent_id": parent, "name": name})
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _destination(client: TestClient, definition: str) -> dict:
    response = client.get(f"{_DEFINITIONS}/{definition}/output-destination")
    assert response.status_code == 200, response.text
    return response.json()


def _choose(client: TestClient, definition: str, folder: str | None):
    return client.patch(f"{_DEFINITIONS}/{definition}", json={"output_folder_id": folder})


def test_outputs_follow_the_pipeline_until_a_shared_folder_is_chosen(
    admin_client: TestClient, project: Project
) -> None:
    root = admin_client.get(f"{_library(project)}/folders/root").json()["id"]
    reports = _folder(admin_client, project, root, "Reports")
    created = admin_client.post(
        _DEFINITIONS,
        json={
            "project_id": str(project.id),
            "name": "Weekly rollup",
            "workspace_kind": "workflow_automation",
        },
    )
    assert created.status_code == 201, created.text
    definition = created.json()["id"]
    assert created.json()["output_folder_id"] is None
    assert _destination(admin_client, definition) == {
        "output_folder_id": None,
        "folder_id": None,
        "follows_pipeline": True,
        "chosen_unavailable": False,
        "steps": [],
    }

    chosen = _choose(admin_client, definition, reports)
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["output_folder_id"] == reports
    assert _destination(admin_client, definition) == {
        "output_folder_id": reports,
        "folder_id": reports,
        "follows_pipeline": False,
        "chosen_unavailable": False,
        "steps": [],
    }

    trashed = admin_client.post(
        f"{_library(project)}/trash", json={"items": [{"type": "folder", "id": reports}]}
    )
    assert trashed.status_code == 200, trashed.text
    assert _destination(admin_client, definition) == {
        "output_folder_id": reports,
        "folder_id": None,
        "follows_pipeline": True,
        "chosen_unavailable": True,
        "steps": [],
    }

    reset = _choose(admin_client, definition, None)
    assert reset.status_code == 200, reset.text
    assert reset.json()["output_folder_id"] is None
    assert _destination(admin_client, definition)["chosen_unavailable"] is False


def test_a_pipeline_refuses_private_trashed_and_unknown_output_folders(
    admin_client: TestClient, project: Project
) -> None:
    root = admin_client.get(f"{_library(project)}/folders/root").json()["id"]
    mine = admin_client.get(f"{_library(project)}/my-files").json()["id"]
    private = _folder(admin_client, project, mine, "Drafts")
    gone = _folder(admin_client, project, root, "Old")
    admin_client.post(
        f"{_library(project)}/trash", json={"items": [{"type": "folder", "id": gone}]}
    )

    for folder, message in (
        (mine, "choose a folder outside My files"),
        (private, "choose a folder outside My files"),
        (gone, "Destination folder not found"),
        (str(uuid.uuid4()), "Destination folder not found"),
    ):
        refused = admin_client.post(
            _DEFINITIONS,
            json={
                "project_id": str(project.id),
                "name": f"Rollup {folder}",
                "workspace_kind": "workflow_automation",
                "output_folder_id": folder,
            },
        )
        assert refused.status_code == 422, refused.text
        assert message in refused.json()["detail"]


def _transform(session: Session, project: Project, user: User, name: str) -> str:
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=name,
        kind=TransformKind.SQL.value,
        source_code="SELECT 1 AS value",
        created_by=user.id,
    )
    session.add(transform)
    session.commit()
    return str(transform.id)


def _step(key: str, name: str, transform: str, folder: str | None = None) -> dict:
    config = {"transform_id": transform}
    if folder is not None:
        config["output_folder_id"] = folder
    return {"node_key": key, "node_type": "transform_run", "display_name": name, "config": config}


def _pipeline_with_steps(client: TestClient, project: Project, nodes: list[dict]):
    return client.post(
        _DEFINITIONS,
        json={
            "project_id": str(project.id),
            "name": f"Step folders {uuid.uuid4()}",
            "workspace_kind": "workflow_automation",
            "retry_policy": {"max_attempts": 1},
            "nodes": nodes,
            "triggers": [
                {"trigger_key": "manual", "trigger_type": "manual", "display_name": "Run"}
            ],
        },
    )


def test_each_step_reports_where_its_new_outputs_land(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    root = admin_client.get(f"{_library(project)}/folders/root").json()["id"]
    asana = _folder(admin_client, project, root, "Asana")
    build = _transform(db_session, project, admin_user, "Build tasks")
    summarize = _transform(db_session, project, admin_user, "Summarize")
    created = _pipeline_with_steps(
        admin_client,
        project,
        [
            _step("build", "Build tasks", build, asana),
            _step("summarize", "Summarize", summarize),
        ],
    )
    assert created.status_code == 201, created.text
    definition = created.json()["id"]
    chosen = {
        "node_key": "build",
        "output_folder_id": asana,
        "folder_id": asana,
        "folder_name": "Asana",
        "inherited": False,
        "chosen_unavailable": False,
    }
    inherited = {
        "node_key": "summarize",
        "output_folder_id": None,
        "folder_id": None,
        "folder_name": None,
        "inherited": True,
        "chosen_unavailable": False,
    }
    assert _destination(admin_client, definition)["steps"] == [chosen, inherited]

    trashed = admin_client.post(
        f"{_library(project)}/trash", json={"items": [{"type": "folder", "id": asana}]}
    )
    assert trashed.status_code == 200, trashed.text
    assert _destination(admin_client, definition)["steps"][0] == {
        **chosen,
        "folder_id": None,
        "folder_name": None,
        "inherited": True,
        "chosen_unavailable": True,
    }

    # A saved folder trashed since does not block an unrelated edit.
    renamed = admin_client.patch(
        f"{_DEFINITIONS}/{definition}",
        json={
            "nodes": [
                _step("build", "Build all tasks", build, asana),
                _step("summarize", "Summarize", summarize),
            ]
        },
    )
    assert renamed.status_code == 200, renamed.text

    cleared = admin_client.patch(
        f"{_DEFINITIONS}/{definition}",
        json={
            "nodes": [
                _step("build", "Build all tasks", build),
                _step("summarize", "Summarize", summarize),
            ]
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert _destination(admin_client, definition)["steps"][0] == {
        **inherited,
        "node_key": "build",
    }


def test_a_step_refuses_folders_it_cannot_use_and_names_the_step(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    mine = admin_client.get(f"{_library(project)}/my-files").json()["id"]
    private = _folder(admin_client, project, mine, "Drafts")
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other project",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    other_root = admin_client.get(f"{_library(other)}/folders/root").json()["id"]
    elsewhere = _folder(admin_client, other, other_root, "Elsewhere")
    build = _transform(db_session, project, admin_user, "Build tasks")

    for folder, reason in (
        (private, "choose a folder outside My files"),
        (elsewhere, "Destination folder not found"),
        ("not-a-folder", "the folder id is not valid"),
    ):
        refused = _pipeline_with_steps(
            admin_client, project, [_step("build", "Sync Asana", build, folder)]
        )
        assert refused.status_code == 422, refused.text
        detail = refused.json()["detail"]
        assert detail.startswith('Step "Sync Asana" cannot save to that folder: '), detail
        assert reason in detail


def test_a_step_without_outputs_cannot_name_a_folder(
    admin_client: TestClient, project: Project
) -> None:
    root = admin_client.get(f"{_library(project)}/folders/root").json()["id"]
    reports = _folder(admin_client, project, root, "Reports")
    refused = _pipeline_with_steps(
        admin_client,
        project,
        [
            {
                "node_key": "check",
                "node_type": "quality_check",
                "display_name": "Check rows",
                "config": {"rule_id": str(uuid.uuid4()), "output_folder_id": reports},
            }
        ],
    )
    assert refused.status_code == 422, refused.text
    assert "unsupported config keys: ['output_folder_id']" in refused.json()["detail"]


def test_a_transform_step_runs_inside_its_own_folder(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = admin_client.get(f"{_library(project)}/folders/root").json()["id"]
    asana = _folder(admin_client, project, root, "Asana")
    build = _transform(db_session, project, admin_user, "Build tasks")
    summarize = _transform(db_session, project, admin_user, "Summarize")
    placed: dict[str, uuid.UUID | None] = {}

    def _fake_execute(_session: Session, transform: Any, **_kwargs: Any) -> TransformResult:
        placed[str(transform.id)] = get_library_folder()
        return TransformResult(
            output_datatable_id=uuid.uuid4(),
            pg_table_name=f"dt_step_folder_{uuid.uuid4().hex[:8]}",
            row_count=0,
            columns=[],
        )

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runs.execution._execute_transform", _fake_execute
    )
    created = _pipeline_with_steps(
        admin_client,
        project,
        [
            _step("build", "Build tasks", build, asana),
            _step("summarize", "Summarize", summarize),
        ],
    )
    assert created.status_code == 201, created.text
    started = admin_client.post(
        f"{_DEFINITIONS}/{created.json()['id']}/runs", json={"run_key": "manual:step-folders"}
    )
    assert started.status_code == 202, started.text
    with tenant_scope(project.tenant_id):
        advance_pipeline_run(
            db_session, project=project, run_id=uuid.UUID(started.json()["id"]), actor_id=None
        )
        db_session.commit()

    assert placed == {build: uuid.UUID(asana), summarize: None}
