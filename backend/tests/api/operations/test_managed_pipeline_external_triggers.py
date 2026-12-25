from __future__ import annotations

import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.models.projects.projects import Project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_signed_external_event_is_idempotent_and_auditable(
    admin_client: TestClient,
    client: TestClient,
    project: Project,
) -> None:
    truck_id = "a0000149-0000-4000-9000-000000000149"
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Truck breakdown ingress",
            "test_scenarios": [
                {
                    "id": "sample-breakdown",
                    "name": "Sample breakdown",
                    "trigger_payload": {"truck_id": truck_id, "reason": "engine fault"},
                    "assertions": [
                        {
                            "id": "routes-complete",
                            "label": "Assigned routes query completes",
                            "node_key": "find_assigned_routes",
                            "metric": "status",
                            "operator": "equals",
                            "expected": "succeeded",
                        }
                    ],
                }
            ],
            "nodes": [
                {
                    "node_key": "find_assigned_routes",
                    "node_type": "ontology_query",
                    "display_name": "Find routes assigned to reported truck",
                    "config": {
                        "entity_types": ["route"],
                        "linked_to": {
                            "target_entity_id": {"$trigger": "truck_id"},
                            "direction": "either",
                        },
                    },
                }
            ],
            "triggers": [
                {
                    "trigger_key": "telematics-breakdown",
                    "trigger_type": "webhook",
                    "display_name": "Telematics breakdown",
                    "config": {
                        "payload_schema": {
                            "type": "object",
                            "properties": {
                                "truck_id": {"type": "string"},
                                "reason": {"type": "string"},
                            },
                            "required": ["truck_id"],
                            "additionalProperties": False,
                        },
                        "test_payload": {"truck_id": truck_id, "reason": "engine fault"},
                        "rate_limit_per_minute": 120,
                    },
                }
            ],
        },
    )
    assert created.status_code == 201, created.text
    definition = created.json()
    trigger_id = definition["triggers"][0]["id"]

    sandbox = admin_client.post(
        f"/api/admin/pipelines/definitions/{definition['id']}/runs",
        json={"test_case_id": "sample-breakdown"},
    )
    assert sandbox.status_code == 202, sandbox.text
    assert sandbox.json()["trigger_reason"] == "manual"
    assert sandbox.json()["input_fingerprints"]["external_trigger_payload"] == {
        "truck_id": truck_id,
        "reason": "engine fault",
    }

    provision = admin_client.post(f"/api/admin/pipelines/triggers/{trigger_id}/external-secret")
    assert provision.status_code == 200, provision.text
    secret = provision.json()["secret"]

    updated = admin_client.patch(
        f"/api/admin/pipelines/definitions/{definition['id']}",
        json={
            "triggers": [
                {
                    "trigger_key": "telematics-breakdown",
                    "trigger_type": "webhook",
                    "display_name": "Telematics breakdown events",
                    "config": definition["triggers"][0]["config"],
                    "enabled": True,
                }
            ]
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["triggers"][0]["id"] == trigger_id
    trigger_status = admin_client.get(f"/api/admin/pipelines/triggers/{trigger_id}/external-status")
    assert trigger_status.json()["provisioned"] is True

    payload = {"truck_id": truck_id, "reason": "engine fault"}
    body = json.dumps(payload, separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    event_id = "telematics-evt-001"
    signature = hmac.new(
        secret.encode(),
        timestamp.encode() + b"." + event_id.encode() + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-Lodge-Timestamp": timestamp,
        "X-Lodge-Event-Id": event_id,
        "X-Lodge-Signature": f"v1={signature}",
    }

    accepted = client.post(
        f"/api/external-triggers/{trigger_id}/events",
        content=body,
        headers=headers,
    )
    assert accepted.status_code == 202, accepted.text
    first = accepted.json()
    assert first["duplicate"] is False

    duplicate = client.post(
        f"/api/external-triggers/{trigger_id}/events",
        content=body,
        headers=headers,
    )
    assert duplicate.status_code == 202, duplicate.text
    assert duplicate.json()["duplicate"] is True
    assert duplicate.json()["run_id"] == first["run_id"]

    deliveries = admin_client.get(f"/api/admin/pipelines/triggers/{trigger_id}/external-deliveries")
    assert deliveries.status_code == 200, deliveries.text
    assert [(row["event_id"], row["run_id"]) for row in deliveries.json()] == [
        (event_id, first["run_id"])
    ]


def test_external_event_rejects_invalid_signature(
    admin_client: TestClient,
    client: TestClient,
    project: Project,
) -> None:
    created = admin_client.post(
        "/api/admin/pipelines/definitions",
        json={
            "project_id": str(project.id),
            "name": "Invalid signature ingress",
            "triggers": [
                {
                    "trigger_key": "external",
                    "trigger_type": "webhook",
                    "config": {
                        "payload_schema": {"type": "object"},
                        "test_payload": {},
                    },
                }
            ],
        },
    ).json()
    trigger_id = created["triggers"][0]["id"]
    admin_client.post(f"/api/admin/pipelines/triggers/{trigger_id}/external-secret")
    admin_client.post(f"/api/admin/pipelines/definitions/{created['id']}/activate")

    response = client.post(
        f"/api/external-triggers/{trigger_id}/events",
        content=b"{}",
        headers={
            "Content-Type": "application/json",
            "X-Lodge-Timestamp": str(int(time.time())),
            "X-Lodge-Event-Id": "bad-signature",
            "X-Lodge-Signature": "v1=" + "0" * 64,
        },
    )
    assert response.status_code == 401
