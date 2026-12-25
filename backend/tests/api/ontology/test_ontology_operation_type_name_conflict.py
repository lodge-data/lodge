"""Creating an operation type under a name the project already uses is a 409.

Regression: the second create tripped the partial unique index
``uq_ontology_operation_type_project_name_active`` and surfaced as a bare 500,
so API callers and agents could not tell the name was taken or by what.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.models.projects.projects import Project
from backend.modules.ontology.operations import operation_types


def _create_entity_type(client: TestClient, project: Project, name: str) -> None:
    response = client.post(
        "/api/admin/entity-types",
        json={
            "project_id": str(project.id),
            "name": name,
            "display_name": name.replace("_", " ").title(),
            "stratum": "operational",
            "operational_config": {
                "enabled": True,
                "initial_state": "queued",
                "states": [{"name": "queued", "display_name": "Queued"}],
            },
        },
    )
    assert response.status_code == 201, response.text


def _operation_type_body(project: Project, *, name: str, target: str) -> dict[str, Any]:
    return {
        "project_id": str(project.id),
        "name": name,
        "display_name": "Set bot task",
        "target_entity_type": target,
        "parameter_schema": {
            "type": "object",
            "properties": {"bot_task": {"type": "string"}},
        },
        "approval_policy": {"requires_approval": False, "allow_auto_execute": True},
        "execution_adapter": "noop",
    }


@pytest.fixture
def two_target_types(admin_client: TestClient, project: Project) -> None:
    _create_entity_type(admin_client, project, "outbox_item")
    _create_entity_type(admin_client, project, "content_piece")


@pytest.mark.usefixtures("two_target_types")
def test_same_name_on_another_target_type_is_a_409_naming_the_existing_type(
    admin_client: TestClient,
    project: Project,
) -> None:
    first = admin_client.post(
        "/api/ontology/operation-types",
        json=_operation_type_body(project, name="set_bot_task", target="outbox_item"),
    )
    assert first.status_code == 201, first.text

    second = admin_client.post(
        "/api/ontology/operation-types",
        json=_operation_type_body(project, name="set_bot_task", target="content_piece"),
    )

    assert second.status_code == 409, second.text
    detail = second.json()["detail"]
    assert detail["code"] == "operation_type_name_taken"
    assert detail["existing_operation_type"] == {
        "id": first.json()["id"],
        "name": "set_bot_task",
        "target_entity_type": "outbox_item",
    }
    assert "'outbox_item'" in detail["message"]
    assert "'content_piece'" in detail["message"]

    # The project still holds exactly the original type, and a distinct name
    # for the second target creates normally.
    listed = admin_client.get(
        "/api/ontology/operation-types", params={"project_id": str(project.id)}
    )
    assert listed.status_code == 200, listed.text
    assert [(row["name"], row["target_entity_type"]) for row in listed.json()] == [
        ("set_bot_task", "outbox_item")
    ]
    renamed = admin_client.post(
        "/api/ontology/operation-types",
        json=_operation_type_body(project, name="set_post_bot_task", target="content_piece"),
    )
    assert renamed.status_code == 201, renamed.text


@pytest.mark.usefixtures("two_target_types")
def test_same_name_on_the_same_target_type_is_a_409_pointing_at_update(
    admin_client: TestClient,
    project: Project,
) -> None:
    body = _operation_type_body(project, name="set_bot_task", target="outbox_item")
    first = admin_client.post("/api/ontology/operation-types", json=body)
    assert first.status_code == 201, first.text

    again = admin_client.post("/api/ontology/operation-types", json=body)

    assert again.status_code == 409, again.text
    detail = again.json()["detail"]
    assert detail["existing_operation_type"]["id"] == first.json()["id"]
    assert "update it" in detail["message"]


@pytest.mark.usefixtures("two_target_types")
def test_name_claimed_between_check_and_insert_is_still_a_409(
    admin_client: TestClient,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A concurrent create can win the name after the pre-check passes. The
    unique index then refuses the insert, and the caller must still get the
    409 with the winner's details rather than a 500."""
    first = admin_client.post(
        "/api/ontology/operation-types",
        json=_operation_type_body(project, name="set_bot_task", target="outbox_item"),
    )
    assert first.status_code == 201, first.text

    real_lookup = operation_types._active_type_with_name
    calls = {"count": 0}

    def lookup_misses_once(*args: Any, **kwargs: Any) -> Any:
        calls["count"] += 1
        if calls["count"] == 1:
            return None
        return real_lookup(*args, **kwargs)

    monkeypatch.setattr(operation_types, "_active_type_with_name", lookup_misses_once)

    raced = admin_client.post(
        "/api/ontology/operation-types",
        json=_operation_type_body(project, name="set_bot_task", target="content_piece"),
    )

    assert calls["count"] == 2
    assert raced.status_code == 409, raced.text
    assert raced.json()["detail"]["existing_operation_type"] == {
        "id": first.json()["id"],
        "name": "set_bot_task",
        "target_entity_type": "outbox_item",
    }
