"""Execute-on-create builds only the response returned to the caller."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.ontology import operations, operations_mutate
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.api.ontology.test_ontology_operations import _seed_entity


@pytest.mark.parametrize("execute,requires_approval", [(True, False), (False, False), (True, True)])
def test_create_serializes_only_the_returned_state(
    admin_client, db_session, project, monkeypatch, execute, requires_approval
):
    entity = _seed_entity(db_session, project)
    operation_id = _note_type(admin_client, project, requires_approval=requires_approval)
    serialized = []
    original = operations._run_reads_with_context

    def read(session, runs, **kwargs):
        serialized.extend(run.status for run in runs)
        return original(session, runs, **kwargs)

    monkeypatch.setattr(operations, "_run_reads_with_context", read)
    monkeypatch.setattr(operations_mutate, "_run_reads_with_context", read)
    response = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": operation_id,
            "target_entity_id": str(entity.id),
            "parameters": {"note": "Reviewed"},
            "execute": execute,
        },
    )
    assert response.status_code == 201, response.text
    expected = "pending_approval" if requires_approval else "succeeded" if execute else "approved"
    assert response.json()["status"] == expected
    assert serialized == [expected]
    db_session.expire_all()
    saved = db_session.get(Entity, entity.id)
    assert saved.properties.get("note") == ("Reviewed" if expected == "succeeded" else None)


def _note_type(admin_client: TestClient, project: Project, *, requires_approval: bool) -> str:
    response = admin_client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": "set_note" if not requires_approval else "reviewed_note",
            "display_name": "Set note",
            "target_entity_type": "church",
            "execution_adapter": "noop",
            "approval_policy": {
                "requires_approval": requires_approval,
                "required_role": "editor",
                "allow_auto_execute": not requires_approval,
            },
            "effect_schema": {
                "version": 1,
                "effects": [
                    {
                        "kind": "update_target_properties",
                        "properties": {"note": {"parameter": "note"}},
                    }
                ],
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_create_can_execute_an_auto_approved_run_in_the_same_request(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One request per click, and the write does not rebuild the entity's
    derived profile: that ran an LLM summary inside every operation."""
    import backend.modules.ontology.entity_profiles.service as profile_service
    from backend.modules.ontology.entity_profiles.service import ensure_entity_profile

    entity = _seed_entity(db_session, project)
    ensure_entity_profile(db_session, entity, generate_llm_summary=False)
    db_session.commit()

    def _no_rebuild(*_a, **_k):
        raise AssertionError("an operation write rebuilt the entity profile")

    monkeypatch.setattr(profile_service, "materialize_entity_profile", _no_rebuild)
    type_id = _note_type(admin_client, project, requires_approval=False)

    response = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": type_id,
            "target_entity_id": str(entity.id),
            "parameters": {"note": "Called them"},
            "execute": True,
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "succeeded"
    db_session.expire_all()
    assert db_session.get(Entity, entity.id).properties["note"] == "Called them"


def test_execute_on_create_leaves_a_run_needing_approval_pending(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project)
    type_id = _note_type(admin_client, project, requires_approval=True)

    response = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": type_id,
            "target_entity_id": str(entity.id),
            "parameters": {"note": "Called them"},
            "execute": True,
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "pending_approval"
    db_session.expire_all()
    assert "note" not in (db_session.get(Entity, entity.id).properties or {})
