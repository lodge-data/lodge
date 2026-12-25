"""Machine intake over HTTP: connector configuration, token-authenticated ingest and health."""

from __future__ import annotations

import json
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.connectors.sources.machine_telemetry import MachineTelemetrySource
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.modules.machine_intake import broker_policy
from backend.modules.machine_intake.ingest import IntakeProcessingError
from backend.tests.integration.pipelines.machine_intake_helpers import recorded_stream
from backend.tests.support.acting_person import acting_as

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]

BASE = "/api/machine-intake"


def _post_connector(
    client: TestClient,
    project: Project,
    name: str = "Cell 1 gateway",
    *,
    password: str | None = None,
    **config: object,
):
    return client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "machine_telemetry",
            "display_name": name,
            "config": config,
            "credentials": {"password": password} if password else {},
        },
    )


def _create(client: TestClient, project: Project, name: str = "Cell 1 gateway", **config) -> dict:
    response = _post_connector(client, project, name, **config)
    assert response.status_code == 200, response.text
    return response.json()


def _token(client: TestClient, connector: dict) -> str:
    response = client.post(f"{BASE}/connectors/{connector['id']}/token")
    assert response.status_code == 200, response.text
    return response.json()["token"]


def _health(client: TestClient, connector: dict) -> dict:
    response = client.get(f"{BASE}/connectors/{connector['id']}/endpoint")
    assert response.status_code == 200, response.text
    return response.json()["health"]


def _ingest(client: TestClient, token: str, records: list[dict], ndjson: bool = False):
    headers = {"Authorization": f"Bearer {token}"}
    if ndjson:
        body = "\n".join(json.dumps(r) for r in records).encode()
        return client.post(
            f"{BASE}/ingest",
            content=body,
            headers={**headers, "Content-Type": "application/x-ndjson"},
        )
    messages = [{"topic": r["topic"], "payload": r["payload"]} for r in records]
    return client.post(f"{BASE}/ingest", json={"messages": messages}, headers=headers)


def test_a_token_is_shown_once_and_messages_start_from_the_default_mapping(
    admin_client: TestClient, project: Project
) -> None:
    connector = _create(admin_client, project)
    token = _token(admin_client, connector)

    assert token.startswith("mti_")
    health = _health(admin_client, connector)
    assert health["token_prefix"] == token[:10]
    assert health["status"] == "waiting"
    mapping = admin_client.get(f"{BASE}/default-mapping").json()
    assert [s["name"] for s in mapping["streams"]] == [
        "machines",
        "work_orders",
        "inspections",
        "parts",
        "locations",
        "operators",
        "agent_decisions",
    ]
    fetched = admin_client.get(f"/api/connectors/{connector['id']}").json()
    assert token not in json.dumps([fetched, health])


def test_the_twins_recorded_stream_can_be_posted_as_ndjson_and_is_received(
    admin_client: TestClient, client: TestClient, project: Project
) -> None:
    connector = _create(admin_client, project)
    records = recorded_stream()[:60]

    response = _ingest(client, _token(admin_client, connector), records, ndjson=True)

    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["received"] == 60
    assert receipt["rejected"] == 0
    assert receipt["accepted"] + receipt["ignored"] == 60
    health = _health(admin_client, connector)
    assert health["status"] == "healthy"
    assert health["messages_received"] == 60


def test_a_resend_is_reported_as_duplicates(
    admin_client: TestClient, client: TestClient, project: Project
) -> None:
    token = _token(admin_client, _create(admin_client, project))
    records = recorded_stream()[:10]
    _ingest(client, token, records)

    receipt = _ingest(client, token, records).json()

    assert receipt["duplicate"] == 10 and receipt["accepted"] == 0


@pytest.mark.parametrize(
    "header", [None, "Basic abc", "Bearer", "Bearer nope", "Bearer mti_" + "0" * 48]
)
def test_an_unknown_or_missing_token_is_refused_with_instructions(
    client: TestClient, header: str | None
) -> None:
    headers = {} if header is None else {"Authorization": header}

    response = client.post(f"{BASE}/ingest", json={"messages": []}, headers=headers)

    assert response.status_code == 401
    assert "Bearer <token>" in response.json()["detail"]
    assert response.headers["www-authenticate"] == "Bearer"


def test_one_sources_token_cannot_write_through_another_sources_project(
    admin_client: TestClient, client: TestClient, project: Project
) -> None:
    first = _create(admin_client, project, name="A")
    second = _create(admin_client, project, name="B")

    _ingest(client, _token(admin_client, first), recorded_stream()[:5])

    a, b = _health(admin_client, first), _health(admin_client, second)
    assert (a["messages_received"], b["messages_received"]) == (5, 0)


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        ({}, "messages"),
        ({"messages": []}, "no messages"),
        ({"messages": [{"payload": {}}]}, "topic"),
        ({"messages": [{"topic": "a", "payload": [1]}]}, "JSON object"),
    ],
)
def test_a_malformed_batch_is_refused_whole_with_a_reason(
    admin_client: TestClient, client: TestClient, project: Project, body: dict, fragment: str
) -> None:
    token = _token(admin_client, _create(admin_client, project))

    response = client.post(
        f"{BASE}/ingest", json=body, headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 422 and fragment in response.json()["detail"]


def test_an_oversized_body_is_refused_before_it_is_parsed(
    admin_client: TestClient, client: TestClient, project: Project
) -> None:
    token = _token(admin_client, _create(admin_client, project))

    response = client.post(
        f"{BASE}/ingest",
        content=b" " * (4 * 1024 * 1024 + 1),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )

    assert response.status_code == 413


def test_a_batch_retained_but_not_applied_asks_the_sender_to_retry(
    admin_client: TestClient, client: TestClient, project: Project, monkeypatch
) -> None:
    token = _token(admin_client, _create(admin_client, project))

    def fail(*_args, **_kwargs):
        raise IntakeProcessingError("write failed")

    monkeypatch.setattr("backend.api.machine_intake.ingest.process_batch", fail)

    response = _ingest(client, token, recorded_stream()[:1])

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert "idempotent" in response.json()["detail"]


def test_a_broker_on_an_internal_address_fails_the_connection_check(monkeypatch) -> None:
    monkeypatch.setattr(broker_policy, "resolve_is_public", lambda host: False)
    source = MachineTelemetrySource(
        credentials={}, config={"transport": "mqtt", "mqtt": {"host": "redis", "port": 6379}}
    )

    reachable, reason = source.check_connection()

    assert not reachable
    assert reason is not None and "PRIVATE_BROKER_HOSTS" in reason


def test_broker_credentials_are_stored_encrypted_and_never_returned(
    admin_client: TestClient, project: Project, admin_user: User, db_session: Session
) -> None:
    connector = _create(
        admin_client,
        project,
        transport="mqtt",
        mqtt={"host": "broker.example.com", "username": "lodge", "tls": True},
        password="hunter2-broker-secret",
    )

    fetched = admin_client.get(f"/api/connectors/{connector['id']}").json()
    assert fetched["config_json"]["mqtt"]["host"] == "broker.example.com"
    assert "hunter2" not in json.dumps([connector, fetched])
    with acting_as(admin_user, project.tenant_id):
        stored = db_session.get(ConnectorConfig, UUID(connector["id"]))
    assert stored is not None and stored.credentials_encrypted
    assert "hunter2" not in str(stored.credentials_encrypted)
    health = _health(admin_client, connector)
    assert (health["connection_state"], health["status"]) == ("disconnected", "stalled")


def test_removing_the_broker_connection_returns_the_connector_to_http_only(
    admin_client: TestClient, project: Project
) -> None:
    connector = _create(
        admin_client, project, transport="mqtt", mqtt={"host": "broker.example.com"}
    )
    assert _health(admin_client, connector)["status"] == "stalled"

    patched = admin_client.patch(
        f"/api/connectors/{connector['id']}", json={"config_json": {"transport": "https_push"}}
    )

    assert patched.status_code == 200, patched.text
    assert "mqtt" not in patched.json()["config_json"]
    health = _health(admin_client, connector)
    assert (health["transport"], health["status"]) == ("https_push", "waiting")


def test_an_invalid_mapping_names_the_field_that_is_wrong(
    admin_client: TestClient, project: Project
) -> None:
    response = _post_connector(
        admin_client, project, mapping={"version": 1, "streams": [{"name": "x"}]}
    )

    assert response.status_code == 400
    assert "entity_type" in response.json()["detail"]


def test_a_rule_violation_in_a_mapping_is_reported_as_text_not_a_server_error(
    admin_client: TestClient, project: Project
) -> None:
    from backend.modules.machine_intake.profiles import machine_cell_profile

    mapping = machine_cell_profile()
    mapping["streams"][1]["entity_type"] = "machine"

    response = _post_connector(admin_client, project, mapping=mapping)

    assert response.status_code == 400
    assert "only one stream" in json.dumps(response.json()["detail"])


def test_the_default_mapping_is_published_for_editing(admin_client: TestClient) -> None:
    mapping = admin_client.get(f"{BASE}/default-mapping").json()

    assert mapping["version"] == 1 and len(mapping["streams"]) == 7


def test_a_source_over_its_message_rate_gets_429_with_the_reason_and_shows_it_in_health(
    admin_client: TestClient, client: TestClient, project: Project, monkeypatch
) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "machine_intake_messages_per_minute", 5)
    connector = _create(admin_client, project)
    token = _token(admin_client, connector)

    allowed = _ingest(client, token, recorded_stream()[:5])
    refused = _ingest(client, token, recorded_stream()[5:8])

    assert allowed.status_code == 200
    assert refused.status_code == 429
    assert "5 messages per minute" in refused.json()["detail"]
    assert int(refused.headers["retry-after"]) >= 1
    health = _health(admin_client, connector)
    assert health["status"] == "throttled" and "per minute" in health["detail"]
    assert health["messages_received"] == 5, "a refused batch is not retained or counted"


def test_the_daily_volume_quota_refuses_until_it_resets(
    admin_client: TestClient, client: TestClient, project: Project, monkeypatch
) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "machine_intake_daily_bytes", 2000)
    token = _token(admin_client, _create(admin_client, project))

    first = _ingest(client, token, recorded_stream()[:3])
    second = _ingest(client, token, recorded_stream()[3:60])

    assert first.status_code == 200
    assert second.status_code == 429 and "daily volume" in second.json()["detail"]
    assert "00:00 UTC" in second.json()["detail"]


def test_a_payload_nested_too_deeply_is_rejected_and_the_request_succeeds(
    admin_client: TestClient, client: TestClient, project: Project
) -> None:
    import base64

    token = _token(admin_client, _create(admin_client, project))
    deep = base64.b64encode(b"[" * 200_000 + b"]" * 200_000).decode()

    response = client.post(
        f"{BASE}/ingest",
        json={"messages": [{"topic": "plant/mes/x", "payload_b64": deep}]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    [result] = response.json()["results"]
    assert (result["status"], result["code"]) == ("rejected", "payload_too_deep")


def test_broker_credentials_without_tls_are_refused_when_the_connector_is_saved(
    admin_client: TestClient, project: Project
) -> None:
    response = _post_connector(
        admin_client,
        project,
        transport="mqtt",
        mqtt={"host": "broker.example.com", "username": "lodge"},
        password="secret",
    )

    assert response.status_code == 400 and "plaintext" in response.json()["detail"]
