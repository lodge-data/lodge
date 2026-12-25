"""Branch trigger inputs are audited on the branch without consuming live events."""

import uuid

import pytest
from fastapi.testclient import TestClient

from backend.core.ontology.branch_scope import BranchScopeViolation
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.branch_trigger_events import start_branch_trigger_event
from backend.tests.api.operations.test_managed_pipeline_trigger_runs import (
    TRUCK_ID,
    _create_definition,
    _runs_url,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_branch_trigger_does_not_switch_branch_scope(db_session) -> None:
    with pytest.raises(BranchScopeViolation, match="selected branch"):
        start_branch_trigger_event(
            db_session,
            project=None,
            definition=None,
            trigger=None,
            branch_id=uuid.uuid4(),
            event_id="event",
            payload={},
            payload_bytes=b"{}",
            actor_id=uuid.uuid4(),
        )


def test_branch_trigger_runs_are_isolated_idempotent_and_leave_main_deliveries_untouched(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    dispatched = []
    monkeypatch.setattr(
        "backend.api.managed_pipelines.trigger_runs.enqueue_managed_pipeline_advance",
        lambda **kwargs: dispatched.append(kwargs["run_id"]),
    )
    definition = _create_definition(admin_client, project)
    trigger_id = definition["triggers"][0]["id"]
    branches = []
    for name in ("first", "second"):
        response = admin_client.post(
            "/api/admin/pipelines/branches", json={"project_id": str(project.id), "name": name}
        )
        assert response.status_code == 201, response.text
        branches.append(response.json()["id"])
    body = {
        "event_id": "shared-event",
        "payload": {"truck_id": TRUCK_ID, "severity": "minor", "odometer": 1},
    }
    main = admin_client.post(_runs_url(definition), json=body)
    assert main.status_code == 202, main.text
    deliveries_url = f"/api/admin/pipelines/triggers/{trigger_id}/external-deliveries"
    before = admin_client.get(deliveries_url).json()
    assert len(before) == 1 and before[0]["run_id"] == main.json()["id"]

    first = admin_client.post(
        _runs_url(definition), headers={"X-Lodge-Branch-Id": branches[0]}, json=body
    )
    repeat = admin_client.post(
        _runs_url(definition), headers={"X-Lodge-Branch-Id": branches[0]}, json=body
    )
    conflict = admin_client.post(
        _runs_url(definition),
        headers={"X-Lodge-Branch-Id": branches[0]},
        json={**body, "payload": {**body["payload"], "severity": "major"}},
    )
    numeric_conflict = admin_client.post(
        _runs_url(definition),
        headers={"X-Lodge-Branch-Id": branches[0]},
        json={**body, "payload": {**body["payload"], "odometer": 1.0}},
    )
    sibling = admin_client.post(
        _runs_url(definition), headers={"X-Lodge-Branch-Id": branches[1]}, json=body
    )
    assert first.status_code == repeat.status_code == sibling.status_code == 202
    assert conflict.status_code == 409
    assert numeric_conflict.status_code == 409
    assert first.json()["id"] == repeat.json()["id"]
    assert len({main.json()["id"], first.json()["id"], sibling.json()["id"]}) == 3
    assert first.json()["input_fingerprints"]["external_trigger_payload"] == body["payload"]
    assert first.json()["input_fingerprints"]["external_trigger_event_id"] == body["event_id"]
    assert first.json()["project_branch_id"] == branches[0]
    assert admin_client.get(deliveries_url).json() == before
    assert len(dispatched) == 3
    for branch_id, expected in zip(branches, (first, sibling)):
        listed = admin_client.get(
            "/api/admin/pipelines/runs",
            headers={"X-Lodge-Branch-Id": branch_id},
            params={"project_id": str(project.id)},
        )
        assert listed.status_code == 200
        assert [run["id"] for run in listed.json()] == [expected.json()["id"]]
