"""A protected state mirror is unavailable, never a new object at its initial state."""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import principal_scope
from backend.models.access.users import User
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, execute_operation_run
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    current_state_for_entity,
    ensure_object_state,
)
from backend.modules.ontology.operations.object_state_bulk import enter_initial_states
from backend.modules.ontology.operations.resource_task import resolve_resource_roles
from backend.modules.ontology.operations.resource_task_selection import select_role_entities
from backend.modules.ontology.rules.dispatch import _schedule_targets
from backend.modules.permissions.data_access.record_admission import UngovernedSession
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.integration.access.test_operation_runs_access import _as, _draft, _protect_property
from backend.tests.support.guest_access import define_dimension, grant_principal, owner_role
from backend.tests.support.http_fixtures import _create_user
from backend.tests.unit.tabular.test_operation_editable_surface import _draft_type, _send_op

pytestmark = [pytest.mark.contract, pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def state_world(db_session: Session, project: Project, admin_user: User):
    actors = {}
    for name in ["Finance", "Operations"]:
        user = _create_user(db_session, email=f"{name.lower()}-{uuid.uuid4().hex}@test.local")
        user.tenant_id = project.tenant_id
        db_session.add(user)
        assert not user.is_admin
        db_session.add(
            ProjectMember(
                project_id=project.id,
                user_id=user.id,
                role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
            )
        )
        actors[name] = user
    db_session.commit()
    with _as(project, admin_user):
        _draft_type(db_session, project)
        operation = _send_op(
            db_session,
            project,
            admin_user,
            allowed_source_states=[],
            approval_policy={"requires_approval": False},
            effect_schema=None,
        )
        target = _draft(db_session, project, "Shared")
        absent = _draft(db_session, project, "Readable without state")
        withheld_absent = _draft(db_session, project, "Protected without state")
        for entity in [target, absent, withheld_absent]:
            entity.properties = {**entity.properties, "capabilities": ["inspect"]}
            db_session.add(entity)
        run = create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=target,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        state = ensure_object_state(db_session, target)
        state.state = "sent"
        state.state_context = {"financial_detail": "Finance-only state context"}
        db_session.add(state)
        db_session.commit()
    keys = define_dimension(db_session, project, "financial", ["finance"])
    for entity in [target, withheld_absent]:
        _protect_property(db_session, keys, entity, "subject", "finance")
    with _as(project, actors["Finance"]) as principal:
        grant_principal(db_session, keys, principal, "finance")
    db_session.commit()
    return SimpleNamespace(
        actors=actors,
        target=target,
        absent=absent,
        withheld_absent=withheld_absent,
        operation=operation,
        run=run,
    )


def _login(client: TestClient, user: User) -> dict[str, str]:
    response = client.post(
        "/api/auth/login", json={"email": user.email, "password": "test-password-1234"}
    )
    assert response.status_code == 200
    assert response.json()["is_admin"] is False
    return {}


def test_actual_runtime_api_distinguishes_withheld_and_readable_absent_state(
    client: TestClient,
    db_session: Session,
    project: Project,
    state_world,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[4] / "sdks/generated/python"))
    from lodge_api_client.models.runtime_object_read import RuntimeObjectRead

    replies = {}
    for name, actor in state_world.actors.items():
        response = client.get(
            "/api/ontology/operational-runtime",
            params={"project_id": str(project.id)},
            headers=_login(client, actor),
        )
        assert response.status_code == 200, response.text
        replies[name] = {row["id"]: row for row in response.json()["objects"]}
        for row in replies[name].values():
            parsed = RuntimeObjectRead.from_dict(row)
            assert parsed.state == row["state"]
            assert parsed.state_visibility == row["state_visibility"]
            assert parsed.to_dict()["state"] == row["state"]
    assert replies["Finance"].keys() == replies["Operations"].keys()
    assert len(replies["Operations"]) == 3
    for name in replies:
        absent = replies[name][str(state_world.absent.id)]
        assert absent["state"] == "drafted"
        assert absent["state_visibility"] == "accessible"
    finance = replies["Finance"][str(state_world.target.id)]
    assert finance["state"] == "sent" and finance["state_visibility"] == "accessible"
    assert finance["state_context"] == {"financial_detail": "Finance-only state context"}
    for entity in [state_world.target, state_world.withheld_absent]:
        item = replies["Operations"][str(entity.id)]
        assert item["state"] is None
        assert item["state_visibility"] == "withheld"
        assert item["state_display_name"] == "Unavailable"
        assert item["state_context"] == {}
        assert "subject" not in item["properties"]
    assert "Finance-only state context" not in repr(replies["Operations"])
    with owner_role(db_session):
        assert (
            db_session.exec(
                select(OntologyObjectState).where(
                    OntologyObjectState.entity_id == state_world.absent.id,
                )
            ).first()
            is None
        )


def test_withheld_state_cannot_advertise_or_execute_even_an_any_state_operation(
    client: TestClient,
    db_session: Session,
    project: Project,
    state_world,
):
    actor = state_world.actors["Operations"]
    response = client.get(
        f"/api/ontology/entities/{state_world.target.id}/operations",
        params={"project_id": str(project.id)},
        headers=_login(client, actor),
    )
    assert response.status_code == 200, response.text
    assert response.json()["operation_types"] == []
    with _as(project, actor):
        assert (
            db_session.execute(text("SELECT current_user")).scalar()
            != db_session.execute(
                text(
                    "SELECT pg_get_userbyid(relowner) FROM pg_class "
                    "WHERE oid='ontology_object_states'::regclass"
                )
            ).scalar()
        )
        assert current_state_for_entity(db_session, state_world.target) is None
        assert current_state_for_entity(db_session, state_world.absent) == "drafted"
        assert (
            enter_initial_states(
                db_session,
                entity_ids=[state_world.absent.id],
                project_id=project.id,
                initial_state="drafted",
                tenant_id=project.tenant_id,
            )
            == 1
        )
        assert ensure_object_state(db_session, state_world.absent).state == "drafted"
        for entity in [state_world.target, state_world.withheld_absent]:
            with pytest.raises(OperationValidationError, match="Current state is unavailable"):
                ensure_object_state(db_session, entity)
        with pytest.raises(OperationValidationError, match="Current state is unavailable"):
            enter_initial_states(
                db_session,
                entity_ids=[state_world.target.id, state_world.withheld_absent.id],
                project_id=project.id,
                initial_state="drafted",
                tenant_id=project.tenant_id,
            )
        with pytest.raises(OperationValidationError, match="Current state is unavailable"):
            execute_operation_run(
                db_session,
                run=state_world.run,
                actor_id=actor.id,
                caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
            )


def test_geo_reads_never_replay_or_offer_actions_from_a_withheld_initial_state(
    client: TestClient,
    project: Project,
    state_world,
):
    headers = _login(client, state_world.actors["Operations"])
    ids = [str(state_world.target.id), str(state_world.absent.id)]
    now = datetime.now(timezone.utc)
    response = client.post(
        "/api/network/geo/object-states",
        headers=headers,
        json={"project_id": str(project.id), "entity_ids": ids},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["withheld_entity_ids"] == [str(state_world.target.id)]
    assert str(state_world.target.id) not in body["actionable_entity_ids"]
    response = client.post(
        "/api/network/geo/object-state-history",
        headers=headers,
        json={
            "project_id": str(project.id),
            "entity_ids": ids,
            "start": (now - timedelta(days=1)).isoformat(),
            "end": now.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    histories = response.json()["histories"]
    assert histories[str(state_world.target.id)] == {
        "entity_type": "email_draft",
        "state_visibility": "withheld",
        "baseline": None,
        "transitions": [],
    }
    assert histories[str(state_world.absent.id)]["baseline"]["state"] == "drafted"


def test_scheduled_and_resource_targets_require_readable_current_state(
    db_session: Session, project: Project, state_world
):
    with _as(project, state_world.actors["Operations"]):
        for config in [{}, {"state": "drafted"}]:
            rule = OperationalRule(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="email_draft",
                trigger_config=config,
            )
            targets = _schedule_targets(db_session, rule=rule, project_id=project.id)
            assert {row.id for row in targets} == {state_world.absent.id}, config
        role = {
            "name": "inspector",
            "selector": {
                "entity_types": ["email_draft"],
                "capability_property": "capabilities",
                "required_capabilities": ["inspect"],
            },
        }
        selected, audit = select_role_entities(
            db_session, run=state_world.run, role=role, frozen_entity_ids=None
        )
        assert [row.id for row in selected] == [state_world.absent.id]
        assert {item["entity_id"] for item in audit["rejected"]} == {
            str(state_world.target.id),
            str(state_world.withheld_absent.id),
        }
        assert all(item["reasons"] == [{"kind": "state_unavailable"}] for item in audit["rejected"])
        state_world.operation.adapter_config = {
            "roles": [{"name": "inspector", "entity_refs": [f"entity:{state_world.target.id}"]}]
        }
        with pytest.raises(OperationValidationError, match="is unavailable"):
            resolve_resource_roles(
                db_session, operation_type=state_world.operation, run=state_world.run
            )


def test_geo_anchor_does_not_offer_an_operation_on_a_withheld_host(
    client: TestClient, db_session: Session, project: Project, admin_user: User, state_world
):
    with _as(project, admin_user):
        state_world.operation.adapter_config = {
            "map_anchor_entity_id": str(state_world.absent.id),
            "plan_entity_id": str(state_world.target.id),
        }
        db_session.add(state_world.operation)
        db_session.commit()
    for name in ["Finance", "Operations"]:
        response = client.post(
            "/api/network/geo/object-states?actions_only=true",
            headers=_login(client, state_world.actors[name]),
            json={"project_id": str(project.id), "entity_ids": [str(state_world.absent.id)]},
        )
        assert response.status_code == 200, response.text
        targets = response.json()["action_target_entity_ids"]
        assert targets == (
            {str(state_world.absent.id): str(state_world.target.id)} if name == "Finance" else {}
        )


def test_explicit_system_materialization_can_initialize_without_reader_admission(
    db_session: Session, project: Project, state_world, monkeypatch: pytest.MonkeyPatch
):
    from backend.workers import access_context

    with principal_scope(None), owner_role(db_session):
        with pytest.raises(UngovernedSession):
            ensure_object_state(db_session, state_world.target)
        monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
        with access_context.scheduler_access_scope():
            rule = OperationalRule(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="email_draft",
                trigger_config={},
            )
            assert {
                row.id for row in _schedule_targets(db_session, rule=rule, project_id=project.id)
            } == {
                state_world.target.id,
                state_world.absent.id,
                state_world.withheld_absent.id,
            }
            assert ensure_object_state(db_session, state_world.target).state == "sent"
            assert (
                enter_initial_states(
                    db_session,
                    entity_ids=[state_world.withheld_absent.id],
                    project_id=project.id,
                    initial_state="drafted",
                    tenant_id=project.tenant_id,
                )
                == 1
            )
