"""GET /ontology/operation-runs/{run_id}/input-snapshot returns the exact verified input."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.input_snapshots import encode_snapshot
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.integration.access.test_operation_runs_access import _protect_property
from backend.tests.support.guest_access import define_dimension, grant_principal
from backend.tests.support.owner_privileges import schema_owner

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_ADMIN = BUILTIN_ROLE_CAPABILITIES["admin"]
_SEALED = "sealed wheel load 4200 N"


def _executed_run(
    session: Session,
    project: Project,
    actor: User,
    monkeypatch,
    *,
    restricted: bool = False,
) -> tuple[OntologyOperationRun, dict]:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="decision_study",
            display_name="Decision study",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "draft",
                "states": [{"name": "draft", "display_name": "Draft"}],
            },
        )
    )
    study = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="decision_study",
        canonical_name="Vehicle trade",
        properties={},
    )
    properties: dict = {"value": _SEALED}
    parameter = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="engineering_parameter",
        canonical_name="Wheel load",
        properties=properties,
    )
    session.add_all([study, parameter])
    session.flush()
    if restricted:
        keys = define_dimension(session, project, "snapshot_access", ["sealed"])
        _protect_property(session, keys, parameter, "value", "sealed")
        grant_principal(session, keys, AccessPrincipal("user", str(actor.id)), "sealed")
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Evaluate trade",
        source_code='def main(context):\n    return {"outputs": []}\n',
    )
    session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=study.id,
                to_entity_id=parameter.id,
                relationship_type="depends_on",
                review_status="accepted",
                properties={},
            ),
            function,
        ]
    )
    session.flush()
    operation = create_operation_type(
        session,
        project=project,
        name="evaluate_trade",
        display_name="Evaluate trade",
        target_entity_type="decision_study",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="function",
        adapter_config={"function_id": str(function.id), "graph_snapshot": {"max_hops": 1}},
        actor_id=actor.id,
    )
    captured: dict = {}

    def evaluate(_session, *, inputs, **_kwargs):
        captured.update({key: value for key, value in inputs[1].items() if key != "kind"})
        return {"outputs": []}

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source",
        evaluate,
    )
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=study,
        actor_id=actor.id,
        caller_capabilities=_ADMIN,
    )
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(actor.id))):
        execute_operation_run(session, run=run, actor_id=actor.id, caller_capabilities=_ADMIN)
    session.commit()
    assert run.status == "succeeded", run.error
    return run, captured


def _url(run_id: uuid.UUID) -> str:
    return f"/api/ontology/operation-runs/{run_id}/input-snapshot"


_RESPONSE_KEYS = {
    "run_id",
    "withheld",
    "reason",
    "sha256",
    "byte_size",
    "schema_version",
    "entity_count",
    "relationship_count",
    "created_at",
    "snapshot",
}


def test_returns_the_exact_stored_input_with_a_verified_digest(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    run, evaluated = _executed_run(db_session, project, admin_user, monkeypatch)

    response = admin_client.get(_url(run.id))

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == _RESPONSE_KEYS
    assert body["withheld"] is False
    assert body["reason"] is None
    assert body["snapshot"] == evaluated
    encoded, digest = encode_snapshot(evaluated)
    assert body["sha256"] == digest == run.result["graph_snapshot_sha256"]
    assert body["byte_size"] == len(encoded)
    assert body["schema_version"] == 1
    assert body["entity_count"] == 2
    assert body["relationship_count"] == 1


def test_a_recorded_digest_that_does_not_match_the_store_is_a_conflict(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    run, _evaluated = _executed_run(db_session, project, admin_user, monkeypatch)
    run.result = {**run.result, "graph_snapshot_sha256": "0" * 64}
    db_session.add(run)
    db_session.commit()

    response = admin_client.get(_url(run.id))

    assert response.status_code == 409
    assert _SEALED not in response.text


def test_a_snapshot_row_stamped_for_another_tenant_is_a_conflict(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    run, _evaluated = _executed_run(db_session, project, admin_user, monkeypatch)
    with schema_owner(db_session):
        db_session.execute(
            text(
                "UPDATE ontology_operation_input_snapshots SET tenant_id = :tenant "
                "WHERE operation_run_id = :run"
            ),
            {"tenant": uuid.uuid4(), "run": run.id},
        )
    db_session.commit()

    response = admin_client.get(_url(run.id))

    assert response.status_code == 409
    assert _SEALED not in response.text


def test_a_run_without_a_graph_input_has_no_snapshot(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    run, _evaluated = _executed_run(db_session, project, admin_user, monkeypatch)
    run.result = {"adapter": "function", "result": {"outputs": []}}
    db_session.add(run)
    db_session.commit()

    response = admin_client.get(_url(run.id))

    assert response.status_code == 404
    assert response.json() == {"detail": "operation run has no input snapshot"}


def _add_viewer(session: Session, project: Project, user: User) -> None:
    session.add(
        ProjectMember(
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(session, key="viewer", tenant_id=None),
        )
    )
    session.commit()


def test_a_member_who_cannot_read_every_dependency_gets_neither_snapshot_nor_index(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
    monkeypatch,
) -> None:
    run, _evaluated = _executed_run(db_session, project, admin_user, monkeypatch, restricted=True)
    _add_viewer(db_session, project, normal_user)

    response = user_client.get(_url(run.id))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["withheld"] is True
    assert body["snapshot"] is None
    assert set(body) == _RESPONSE_KEYS
    assert body["sha256"] is None
    assert _SEALED not in response.text
    assert run.result["graph_snapshot_sha256"] not in response.text


def test_a_member_who_can_read_every_dependency_gets_the_snapshot(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
    monkeypatch,
) -> None:
    run, evaluated = _executed_run(db_session, project, admin_user, monkeypatch)
    _add_viewer(db_session, project, normal_user)

    response = user_client.get(_url(run.id))

    assert response.status_code == 200, response.text
    assert response.json()["snapshot"] == evaluated


def test_a_caller_outside_the_project_is_denied(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    run, _evaluated = _executed_run(db_session, project, admin_user, monkeypatch)

    response = user_client.get(_url(run.id))

    assert response.status_code in {403, 404}
    assert _SEALED not in response.text


def test_a_run_whose_tenant_left_its_project_is_not_found(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    run, _evaluated = _executed_run(db_session, project, admin_user, monkeypatch)
    db_session.execute(
        text("UPDATE ontology_operation_runs SET tenant_id = :tenant WHERE id = :id"),
        {"tenant": uuid.uuid4(), "id": run.id},
    )
    db_session.commit()

    response = admin_client.get(_url(run.id))

    assert response.status_code == 404
