from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.pipelines import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.trigger_bindings import resolve_trigger_bindings

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

TRUCK_ID = "a0000149-0000-4000-9000-000000000149"
FIND_ROUTES_CONFIG = {
    "entity_types": ["route"],
    "linked_to": {"target_entity_id": {"$trigger": "truck_id"}, "direction": "either"},
}


def _create_definition(admin_client: TestClient, project: Project) -> dict:
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Truck breakdown intake",
            "nodes": [
                {
                    "node_key": "find_assigned_routes",
                    "node_type": "ontology_query",
                    "display_name": "Find routes assigned to reported truck",
                    "config": FIND_ROUTES_CONFIG,
                }
            ],
            "triggers": [
                {
                    "trigger_key": "breakdown",
                    "trigger_type": "webhook",
                    "display_name": "Telematics breakdown",
                    "config": {
                        "payload_schema": {
                            "type": "object",
                            "properties": {
                                "truck_id": {"type": "string"},
                                "severity": {"type": "string", "enum": ["minor", "major"]},
                                "odometer": {"type": "integer"},
                            },
                            "required": ["truck_id", "severity"],
                        },
                        "test_payload": {"truck_id": TRUCK_ID, "severity": "minor"},
                    },
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


def _runs_url(definition: dict, trigger_key: str = "breakdown") -> str:
    return f"/api/admin/pipelines/definitions/{definition['id']}/triggers/{trigger_key}/runs"


def test_run_with_inputs_starts_a_live_webhook_run_bound_to_the_inputs(
    admin_client: TestClient,
    admin_user: User,
    project: Project,
    db_session: Session,
) -> None:
    definition = _create_definition(admin_client, project)
    trigger_id = definition["triggers"][0]["id"]
    payload = {"truck_id": TRUCK_ID, "severity": "major", "odometer": 120344}

    started = admin_client.post(
        _runs_url(definition), json={"payload": payload, "event_id": "form-1"}
    )

    assert started.status_code == 202, started.text
    run = started.json()
    assert run["trigger_reason"] == "webhook"
    assert run["trigger_id"] == trigger_id
    assert run["input_fingerprints"]["external_trigger_payload"] == payload
    assert run["input_fingerprints"]["external_trigger_event_id"] == "form-1"
    row = db_session.get(ManagedPipelineRun, uuid.UUID(run["id"]))
    assert row is not None
    assert row.actor_id == admin_user.id
    assert row.service_identity is None

    node = ExecutionNode(
        node_key="find_assigned_routes",
        node_type="ontology_query",
        config=FIND_ROUTES_CONFIG,
        dependencies=[],
        enabled=True,
    )
    resolved = resolve_trigger_bindings(node, row.input_fingerprints)
    assert resolved.config["linked_to"]["target_entity_id"] == TRUCK_ID

    deliveries = admin_client.get(f"/api/admin/pipelines/triggers/{trigger_id}/external-deliveries")
    assert [(item["event_id"], item["run_id"], item["status"]) for item in deliveries.json()] == [
        ("form-1", run["id"], "enqueued")
    ]


def test_resending_an_event_id_returns_the_original_run(
    admin_client: TestClient, project: Project
) -> None:
    definition = _create_definition(admin_client, project)
    body = {"payload": {"truck_id": TRUCK_ID, "severity": "minor"}, "event_id": "form-2"}

    first = admin_client.post(_runs_url(definition), json=body)
    again = admin_client.post(_runs_url(definition), json=body)
    reused = admin_client.post(
        _runs_url(definition),
        json={**body, "payload": {"truck_id": TRUCK_ID, "severity": "major"}},
    )

    assert first.status_code == 202, first.text
    assert again.status_code == 202, again.text
    assert again.json()["id"] == first.json()["id"]
    assert reused.status_code == 409
    assert "event id was already used" in reused.text


def test_trigger_run_is_offered_before_response_and_not_duplicated_on_retry(
    admin_client, project, db_session, monkeypatch
):
    from fastapi import HTTPException

    from backend.api.managed_pipelines import trigger_runs as api

    definition = _create_definition(admin_client, project)
    body = {"payload": {"truck_id": TRUCK_ID, "severity": "minor"}, "event_id": "retry-render"}
    offers = []
    monkeypatch.setattr(api, "enqueue_managed_pipeline_advance", lambda **kw: offers.append(kw))
    original = api._run_read

    def unavailable(*_args, **_kwargs):
        raise HTTPException(status_code=503, detail="response unavailable")

    monkeypatch.setattr(api, "_run_read", unavailable)
    assert admin_client.post(_runs_url(definition), json=body).status_code == 503
    assert len(offers) == 1
    assert db_session.get(ManagedPipelineRun, offers[0]["run_id"]) is not None
    monkeypatch.setattr(api, "_run_read", original)
    retry = admin_client.post(_runs_url(definition), json=body)
    assert retry.status_code == 202, retry.text
    assert retry.json()["id"] == str(offers[0]["run_id"])
    assert len(offers) == 1


def test_omitted_event_id_starts_a_new_run_each_time(
    admin_client: TestClient, project: Project
) -> None:
    definition = _create_definition(admin_client, project)
    body = {"payload": {"truck_id": TRUCK_ID, "severity": "minor"}}

    first = admin_client.post(_runs_url(definition), json=body)
    second = admin_client.post(_runs_url(definition), json=body)

    assert first.status_code == 202 and second.status_code == 202
    assert first.json()["id"] != second.json()["id"]


@pytest.mark.parametrize(
    ("payload", "named"),
    [
        ({"severity": "minor"}, "missing required field 'truck_id'"),
        ({"truck_id": TRUCK_ID, "severity": "minor", "driver": "Ann"}, "unknown field 'driver'"),
        ({"truck_id": TRUCK_ID, "severity": "minor", "odometer": "far"}, "field 'odometer'"),
        ({"truck_id": TRUCK_ID, "severity": "total"}, "field 'severity'"),
    ],
)
def test_invalid_inputs_are_refused_naming_the_field(
    admin_client: TestClient,
    project: Project,
    db_session: Session,
    payload: dict,
    named: str,
) -> None:
    definition = _create_definition(admin_client, project)
    trigger_id = definition["triggers"][0]["id"]

    response = admin_client.post(_runs_url(definition), json={"payload": payload})

    assert response.status_code == 422, response.text
    assert named in response.json()["detail"]
    deliveries = admin_client.get(f"/api/admin/pipelines/triggers/{trigger_id}/external-deliveries")
    assert deliveries.json() == []


def test_only_an_enabled_webhook_trigger_takes_inputs(
    admin_client: TestClient, project: Project
) -> None:
    definition = _create_definition(admin_client, project)
    payload = {"payload": {"truck_id": TRUCK_ID, "severity": "minor"}}

    missing = admin_client.post(_runs_url(definition, "no-such-trigger"), json=payload)
    disabled_definition = admin_client.patch(
        f"/api/admin/pipelines/definitions/{definition['id']}",
        json={
            "triggers": [
                {
                    **{
                        key: definition["triggers"][0][key]
                        for key in ("trigger_key", "trigger_type", "display_name", "config")
                    },
                    "enabled": False,
                }
            ],
            "nodes": [],
        },
    )
    assert disabled_definition.status_code == 200, disabled_definition.text
    disabled = admin_client.post(_runs_url(definition), json=payload)

    assert missing.status_code == 404
    assert disabled.status_code == 404


def test_manual_trigger_does_not_take_inputs(admin_client: TestClient, project: Project) -> None:
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Manual only",
            "triggers": [
                {"trigger_key": "manual", "trigger_type": "manual", "display_name": "Manual"}
            ],
        },
    ).json()

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{created['id']}/triggers/manual/runs",
        json={"payload": {}},
    )

    assert response.status_code == 404
    assert "no enabled webhook trigger 'manual'" in response.text


def test_runs_endpoint_refuses_raw_trigger_payload_fingerprints(
    admin_client: TestClient, project: Project
) -> None:
    definition = _create_definition(admin_client, project)

    response = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={"input_fingerprints": {"external_trigger_payload": {"truck_id": TRUCK_ID}}},
    )

    assert response.status_code == 422
    assert "external_trigger_payload" in response.text


def test_run_with_inputs_requires_pipeline_management(
    admin_client: TestClient,
    project: Project,
    normal_user: User,
) -> None:
    import backend.core.auth.tokens as tokens

    definition = _create_definition(admin_client, project)
    admin_client.headers.update(
        {"Authorization": f"Bearer {tokens.issue_token_pair(normal_user).access_token}"}
    )

    response = admin_client.post(
        _runs_url(definition),
        json={"payload": {"truck_id": TRUCK_ID, "severity": "minor"}},
    )

    assert response.status_code == 403
