from __future__ import annotations

from fastapi.testclient import TestClient

from backend.models.projects.projects import Project


def test_operation_type_patch_preserves_omitted_fields(
    admin_client: TestClient,
    project: Project,
) -> None:
    entity_type = admin_client.post(
        "/api/admin/entity-types",
        json={
            "project_id": str(project.id),
            "name": "campaign",
            "display_name": "Campaign",
            "stratum": "operational",
            "operational_config": {
                "enabled": True,
                "initial_state": "new",
                "states": [
                    {"name": "new", "display_name": "New"},
                    {"name": "drafted", "display_name": "Drafted"},
                ],
            },
        },
    )
    assert entity_type.status_code == 201, entity_type.text

    created = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "draft_campaign",
            "display_name": "Draft campaign",
            "description": "Create the governed draft.",
            "target_entity_type": "campaign",
            "parameter_schema": {
                "type": "object",
                "properties": {"subject": {"type": "string"}},
            },
            "allowed_source_states": ["new"],
            "resulting_state": "drafted",
            "approval_policy": {
                "requires_approval": False,
                "allow_auto_execute": True,
            },
            "side_effect_kind": "none",
            "execution_adapter": "noop",
            "adapter_config": {"marker": "preserve"},
            "effect_schema": {
                "version": 1,
                "effects": [
                    {
                        "kind": "update_target_properties",
                        "properties": {"subject": {"parameter": "subject"}},
                    }
                ],
            },
        },
    )
    assert created.status_code == 201, created.text
    original = created.json()

    patched = admin_client.patch(
        f"/api/ontology/operation-types/{original['id']}",
        json={
            "parameter_schema": {
                **original["parameter_schema"],
                "additionalProperties": False,
            }
        },
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()

    assert body["parameter_schema"]["additionalProperties"] is False
    for field in (
        "display_name",
        "description",
        "target_entity_type",
        "allowed_source_states",
        "resulting_state",
        "approval_policy",
        "side_effect_kind",
        "execution_adapter",
        "adapter_config",
        "effect_schema",
    ):
        assert body[field] == original[field]

    cleared = admin_client.patch(
        f"/api/ontology/operation-types/{original['id']}",
        json={"description": None, "resulting_state": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["description"] is None
    assert cleared.json()["resulting_state"] is None
    assert cleared.json()["effect_schema"] == original["effect_schema"]
