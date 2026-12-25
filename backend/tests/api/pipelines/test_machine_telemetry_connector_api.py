"""Machine telemetry is a connector: creating one gives it a live pipeline, its receive
endpoint is reached through the connector, and the standalone intake-source API is gone."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.audit.logs import AuditLog
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines.definitions import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineTrigger,
)
from backend.models.projects.projects import Project
from backend.modules.machine_intake.adoption import adopt_connectors
from backend.tests.conftest import _token_for

pytestmark = pytest.mark.usefixtures("redis_client", "async_redis")

MESSAGE = {
    "topic": "spBv1.0/larkspur/DDATA/cell1/VMC1",
    "payload": {
        "timestamp": 1772431200000,
        "seq": 1,
        "metrics": [{"name": "Execution", "value": "RUN"}],
    },
}


def _create(client: TestClient, project: Project, **config: object) -> dict:
    response = client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "machine_telemetry",
            "display_name": "Cell 1 gateway",
            "config": config,
            "credentials": {},
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _pipelines(session: Session, connector_id: str) -> list[ManagedPipelineDefinition]:
    return list(
        session.exec(
            select(ManagedPipelineDefinition)
            .join(
                ManagedPipelineNode,
                col(ManagedPipelineNode.definition_id) == col(ManagedPipelineDefinition.id),
            )
            .where(ManagedPipelineNode.config["connector_id"].as_string() == connector_id)
        ).all()
    )


def _ingest(client: TestClient, token: str) -> object:
    return client.post(
        "/api/machine-intake/ingest",
        content=json.dumps({"messages": [MESSAGE]}),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )


def test_creating_the_connector_creates_no_pipeline_until_a_person_asks_for_its_live_one(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    connector = _create(admin_client, project)
    # A connection is credentials only; its live pipeline is created deliberately.
    assert _pipelines(db_session, connector["id"]) == []
    view = admin_client.get(f"/api/connectors/{connector['id']}").json()
    assert view["waiting_events"] == 0 and view["waiting_reason"] is None

    created = admin_client.post(
        f"/api/connectors/{connector['id']}/pipelines", json={"name": "Cell 4 live"}
    )

    assert created.status_code == 201, created.text
    assert created.json()["name"] == "Cell 4 live"
    db_session.expire_all()
    [definition] = _pipelines(db_session, connector["id"])
    assert str(definition.id) == created.json()["id"]
    nodes = {
        node.node_key: node
        for node in db_session.exec(
            select(ManagedPipelineNode).where(
                col(ManagedPipelineNode.definition_id) == definition.id
            )
        ).all()
    }
    assert nodes["read_live_data"].node_type == "connector_sync"
    assert nodes["map_into_ontology"].node_type == "datatable_materialization"
    assert nodes["map_into_ontology"].config == {"mode": "apply_mapping"}
    assert [dep["node_key"] for dep in nodes["map_into_ontology"].dependencies] == [
        "read_live_data"
    ]
    triggers = db_session.exec(
        select(ManagedPipelineTrigger).where(
            col(ManagedPipelineTrigger.definition_id) == definition.id
        )
    ).all()
    stream = next(trigger for trigger in triggers if trigger.trigger_type == "stream")
    assert stream.config["connector_id"] == connector["id"]
    assert stream.config["window_delay_seconds"] == 5
    assert definition.triggers_enabled


def test_a_name_held_by_a_pipeline_the_caller_cannot_see_is_a_conflict(
    admin_client: TestClient, db_session: Session, project: Project, monkeypatch
) -> None:
    connector = _create(admin_client, project)
    first = admin_client.post(
        f"/api/connectors/{connector['id']}/pipelines", json={"name": "Cell 4 live"}
    )
    assert first.status_code == 201, first.text
    # The caller's name check cannot see the pipeline holding the name (row
    # security hides it); the unique index still refuses the clash.
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.definitions.service._ensure_unique_name",
        lambda *_args, **_kwargs: None,
    )

    clash = admin_client.post(
        f"/api/connectors/{connector['id']}/pipelines", json={"name": "Cell 4 live"}
    )

    assert clash.status_code == 409, clash.text
    assert clash.json()["detail"] == "pipeline name already exists in this project"
    # The test shares the request's connection, so it clears the failed flush too.
    db_session.rollback()
    assert len(_pipelines(db_session, connector["id"])) == 1


def test_a_config_that_cannot_run_is_refused_when_saved(
    admin_client: TestClient, project: Project
) -> None:
    response = admin_client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "machine_telemetry",
            "display_name": "Broken",
            "config": {"transport": "mqtt"},
            "credentials": {},
        },
    )
    assert response.status_code == 400
    assert "broker settings" in response.text


def test_the_gateway_token_is_shown_once_and_a_new_one_revokes_the_old(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    connector = _create(admin_client, project)
    endpoint = admin_client.get(f"/api/machine-intake/connectors/{connector['id']}/endpoint")
    assert endpoint.status_code == 200, endpoint.text
    assert endpoint.json()["ingest_path"] == "/api/machine-intake/ingest"
    assert endpoint.json()["health"]["status"] == "waiting"
    assert endpoint.json()["can_issue_token"] is True
    assert "token" not in endpoint.json() and "token_hash" not in endpoint.json()["health"]

    first = admin_client.post(f"/api/machine-intake/connectors/{connector['id']}/token")
    assert first.status_code == 200, first.text
    token = first.json()["token"]
    assert token.startswith("mti_") and token.startswith(first.json()["token_prefix"])
    received = _ingest(admin_client, token)
    assert received.status_code == 200, received.text
    assert received.json()["accepted"] == 1

    second = admin_client.post(f"/api/machine-intake/connectors/{connector['id']}/token")
    issued = db_session.exec(
        select(AuditLog)
        .where(col(AuditLog.event_type) == "machine_telemetry.gateway_token.issue")
        .where(col(AuditLog.target_id) == connector["id"])
    ).all()
    assert len(issued) == 2
    assert all(token not in json.dumps(event.details) for event in issued)
    assert _ingest(admin_client, token).status_code == 401
    assert _ingest(admin_client, second.json()["token"]).json()["duplicate"] == 1
    health = admin_client.get(f"/api/machine-intake/connectors/{connector['id']}/endpoint").json()[
        "health"
    ]
    assert (health["status"], health["messages_accepted"]) == ("healthy", 1)


def test_a_disconnected_connector_refuses_messages(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    connector = _create(admin_client, project)
    token = admin_client.post(f"/api/machine-intake/connectors/{connector['id']}/token").json()[
        "token"
    ]
    row = db_session.get(ConnectorConfig, connector["id"])
    assert row is not None
    row.status = "disconnected"
    db_session.add(row)
    db_session.commit()

    assert _ingest(admin_client, token).status_code == 403


def test_outsiders_cannot_read_health_or_issue_tokens(
    admin_client: TestClient, project: Project, normal_user
) -> None:
    connector = _create(admin_client, project)
    admin_client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})

    for method, path in (
        ("get", "endpoint"),
        ("post", "token"),
        ("get", "rejections"),
    ):
        response = getattr(admin_client, method)(
            f"/api/machine-intake/connectors/{connector['id']}/{path}"
        )
        assert response.status_code == 404, (path, response.text)


def test_the_standalone_intake_source_api_is_gone(
    admin_client: TestClient, project: Project
) -> None:
    listing = admin_client.get(
        "/api/machine-intake/sources", params={"project_id": str(project.id)}
    )
    created = admin_client.post(
        "/api/machine-intake/sources",
        json={"project_id": str(project.id), "name": "Old style"},
    )
    assert listing.status_code in (404, 405)
    assert created.status_code in (404, 405)
    assert admin_client.get("/api/machine-intake/default-mapping").status_code == 200


def test_adoption_pipes_an_unpiped_connector_once_and_never_duplicates(
    admin_client: TestClient, db_session: Session, project: Project, session_factory
) -> None:
    piped = _create(admin_client, project)
    orphan = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="machine_telemetry",
        display_name="Migrated gateway",
        credentials_encrypted=db_session.get(ConnectorConfig, piped["id"]).credentials_encrypted,
        config_json={},
        status="active",
    )
    db_session.add(orphan)
    db_session.commit()

    first = adopt_connectors(session_factory)
    second = adopt_connectors(session_factory)

    assert {connector_id for connector_id, _ in first.created} == {
        orphan.id,
        uuid.UUID(piped["id"]),
    }
    assert second.created == []
    assert {str(connector_id) for connector_id in second.already_piped} == {
        str(orphan.id),
        piped["id"],
    }
    assert len(_pipelines(db_session, str(orphan.id))) == 1
    assert len(_pipelines(db_session, piped["id"])) == 1
