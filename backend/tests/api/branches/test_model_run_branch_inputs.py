"""Inherited models run against isolated branch snapshots without losing evidence."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelRun
from backend.models.projects.projects import Project
from backend.tests.api.modeling.test_model_run_native_inputs import _native_table, _tenant_scoped_storage
from backend.tests.support.model_runner_fixtures import RunnerHarness, video_world

pytestmark = pytest.mark.integration


def test_inherited_model_admits_branch_snapshot_without_cross_branch_access(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _tenant_scoped_storage(monkeypatch, tmp_path)
    world = video_world(admin_client, db_session, project, admin_user)
    harness = RunnerHarness(admin_client, db_session, monkeypatch, world)
    branches = []
    for name in ("input", "other"):
        response = admin_client.post(
            "/api/admin/pipelines/branches", json={"project_id": str(project.id), "name": name}
        )
        assert response.status_code == 201, response.text
        branches.append(response.json()["id"])
    with selected_branch_scope(uuid.UUID(branches[0])):
        table = _native_table(db_session, project)
        db_session.commit()
        assert str(table.project_branch_id) == branches[0]
        table_id, transaction_id = str(table.id), str(table.live_transaction_id)

    body = world.run_body()
    body["inputs"][1].update(table_id=table_id, transaction_id=transaction_id)
    url = f"/api/models/{world.model['id']}/runs"
    for headers in ({}, {"X-Lodge-Branch-Id": branches[1]}):
        denied = admin_client.post(url, headers=headers, json=body)
        assert denied.status_code == 404, denied.text
    created = admin_client.post(url, headers={"X-Lodge-Branch-Id": branches[0]}, json=body)
    assert created.status_code == 202, created.text
    assert created.json()["project_branch_id"] == branches[0]
    assert created.json()["input_bindings"][1]["transaction_id"] == transaction_id
    run_id = uuid.UUID(created.json()["id"])
    listed = admin_client.get(url, headers={"X-Lodge-Branch-Id": branches[0]})
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [str(run_id)]
    assert admin_client.get(url).json() == []
    assert admin_client.get(url, headers={"X-Lodge-Branch-Id": branches[1]}).json() == []
    tracking_url = f"/api/models/{world.model['id']}/run-tracking"
    tracking = admin_client.get(
        tracking_url, headers={"X-Lodge-Branch-Id": branches[0]}, params={"run_ids": str(run_id)}
    )
    assert tracking.status_code == 200, tracking.text
    assert [row["run"]["id"] for row in tracking.json()["runs"]] == [str(run_id)]
    datasets = admin_client.get(
        f"/api/models/{world.model['id']}/datasets", headers={"X-Lodge-Branch-Id": branches[0]}
    )
    assert datasets.status_code == 200, datasets.text
    assert any(row["table_id"] == table_id for row in datasets.json()["datasets"])
    assert admin_client.get(tracking_url, params={"run_ids": str(run_id)}).status_code == 404
    assert admin_client.get(
        tracking_url, headers={"X-Lodge-Branch-Id": branches[1]}, params={"run_ids": str(run_id)}
    ).status_code == 404
    with selected_branch_scope(uuid.UUID(branches[0])):
        run = db_session.get(ModelRun, run_id)
        assert run is not None and run.project_branch_id == uuid.UUID(branches[0])
    assert admin_client.get(f"/api/model-runs/{run_id}").status_code == 404
    assert admin_client.get(
        f"/api/model-runs/{run_id}", headers={"X-Lodge-Branch-Id": branches[1]}
    ).status_code == 404

    inherited = admin_client.post(
        url, headers={"X-Lodge-Branch-Id": branches[0]}, json=world.run_body()
    )
    assert inherited.status_code == 202, inherited.text
    assert inherited.json()["project_branch_id"] == branches[0]
    assert inherited.json()["input_bindings"][1]["transaction_id"] == str(
        world.context.live_transaction_id
    )
    unsupported = admin_client.post(
        url,
        headers={"X-Lodge-Branch-Id": branches[0]},
        json={**body, "run_kind": "train", "inputs": [{**body["inputs"][0], "role": "train"}]},
    )
    assert unsupported.status_code == 409, unsupported.text
    harness.step()
    claimed = harness.claim()
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["run_id"] == str(run_id)
    harness.step()
    inherited_run = admin_client.get(
        f"/api/model-runs/{inherited.json()['id']}", headers={"X-Lodge-Branch-Id": branches[0]}
    )
    assert inherited_run.status_code == 200, inherited_run.text
    assert inherited_run.json()["phase"] == "awaiting_runner"

    def deny_run(*_args, **_kwargs):
        raise HTTPException(status_code=403, detail="Input no longer readable")

    monkeypatch.setattr("backend.modules.modeling.snapshot_access.require_run", deny_run)
    denied_datasets = admin_client.get(
        f"/api/models/{world.model['id']}/datasets", headers={"X-Lodge-Branch-Id": branches[0]}
    )
    assert denied_datasets.status_code == 403
