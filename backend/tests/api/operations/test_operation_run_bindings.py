"""Effect properties bound to the run's own facts with ``{"run": "<field>"}``.

A governed sign-off (approval restricted to a decision-authority role,
self-approval refused) writes its signer onto the record instead of leaving
the signer only in the run's audit trail. These tests drive the REST routes
the approvals queue uses, so the approver the effect writes is the one the
real approval recorded.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.auth.tokens import issue_token_pair
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.effects_refs import RUN_BINDING_FIELDS
from backend.modules.permissions import role_definitions
from backend.modules.permissions.members import add_member, add_member_with_role_id
from backend.tests.conftest import _create_user
from backend.tests.support.acting_person import join_organization

pytestmark = pytest.mark.integration

RUNS = "/api/ontology/operation-runs"
EVERY_RUN_FIELD = {f"run_{field}": {"run": field} for field in sorted(RUN_BINDING_FIELDS)}


@pytest.fixture
def world(db_session: Session, project: Project) -> dict[str, Any]:
    """A decision type, an analyst who proposes (built-in editor), and a
    decision authority holding a custom ``decision_authority`` role."""
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="decision_episode",
            display_name="Decision episode",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "awaiting_signature",
                "states": [
                    {"name": "awaiting_signature", "display_name": "Awaiting signature"},
                    {"name": "signed", "display_name": "Signed"},
                ],
            },
        )
    )
    analyst = _create_user(db_session, email="analyst@test.local")
    authority = _create_user(db_session, email="authority@test.local")
    join_organization(db_session, analyst, project.tenant_id)
    join_organization(db_session, authority, project.tenant_id)
    add_member(db_session, project_id=project.id, user_id=analyst.id, role="editor")
    authority_role = role_definitions.create_role(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope="project",
        key="decision_authority",
        name="Decision authority",
        capabilities=sorted(BUILTIN_ROLE_CAPABILITIES["editor"]),
        actor_capabilities=KNOWN_CAPABILITIES,
    )
    add_member_with_role_id(
        db_session, project_id=project.id, user_id=authority.id, role_id=authority_role.id
    )
    db_session.commit()
    return {"analyst": analyst, "authority": authority}


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token_pair(user).access_token}"}


def _create_type(
    client: TestClient,
    admin_user: User,
    project: Project,
    *,
    name: str,
    properties: dict[str, Any],
    approval_policy: dict[str, Any],
):
    return client.post(
        "/api/ontology/operation-types",
        headers=_auth(admin_user),
        json={
            "project_id": str(project.id),
            "name": name,
            "display_name": name.replace("_", " ").title(),
            "target_entity_type": "decision_episode",
            "resulting_state": "signed",
            "approval_policy": approval_policy,
            "effect_schema": {
                "version": 1,
                "effects": [{"kind": "update_target_properties", "properties": properties}],
            },
        },
    )


def _sign_decision_type(
    client: TestClient, admin_user: User, project: Project, properties: dict[str, Any]
) -> dict[str, Any]:
    response = _create_type(
        client,
        admin_user,
        project,
        name="sign_decision",
        properties=properties,
        approval_policy={
            "requires_approval": True,
            "approver_roles": ["decision_authority"],
            "allow_self_approval": False,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _target(db_session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="decision_episode",
        canonical_name=f"Vehicle trade {uuid.uuid4().hex[:6]}",
        properties={"signed_by": "someone-else"},
    )
    db_session.add(entity)
    db_session.commit()
    return entity


def _propose(
    client: TestClient, proposer: User, operation_type: dict[str, Any], target: Entity
) -> str:
    response = client.post(
        RUNS,
        headers=_auth(proposer),
        json={"operation_type_id": operation_type["id"], "target_entity_id": str(target.id)},
    )
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "pending_approval"
    return response.json()["id"]


def _run(db_session: Session, run_id: str) -> OntologyOperationRun:
    db_session.expire_all()
    run = db_session.get(OntologyOperationRun, uuid.UUID(run_id))
    assert run is not None
    return run


def _properties(db_session: Session, target: Entity) -> dict[str, Any]:
    db_session.expire_all()
    entity = db_session.get(Entity, target.id)
    assert entity is not None
    return dict(entity.properties or {})


def test_approved_sign_off_writes_the_real_approver(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _sign_decision_type(
        client,
        admin_user,
        project,
        {"signed_by": {"run": "approved_by"}, "signed_at": {"run": "approved_at"}},
    )
    target = _target(db_session, project)
    run_id = _propose(client, world["analyst"], op, target)

    # Executing before approval is refused, so the binding never renders
    # against a run whose approver is still unknown.
    early = client.post(f"{RUNS}/{run_id}/execute", headers=_auth(world["analyst"]))
    assert early.status_code == 403, early.text
    assert _properties(db_session, target)["signed_by"] == "someone-else"

    approved = client.post(f"{RUNS}/{run_id}/approve", headers=_auth(world["authority"]))
    assert approved.status_code == 200, approved.text
    executed = client.post(f"{RUNS}/{run_id}/execute", headers=_auth(world["analyst"]))
    assert executed.status_code == 200, executed.text
    assert executed.json()["status"] == "succeeded"

    run = _run(db_session, run_id)
    assert run.approved_by == world["authority"].id
    assert run.approved_at is not None
    props = _properties(db_session, target)
    assert props["signed_by"] == str(world["authority"].id)
    assert props["signed_at"] == run.approved_at.isoformat()


def test_every_run_field_renders_from_the_run(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _sign_decision_type(client, admin_user, project, EVERY_RUN_FIELD)
    target = _target(db_session, project)
    run_id = _propose(client, world["analyst"], op, target)
    assert (
        client.post(f"{RUNS}/{run_id}/approve", headers=_auth(world["authority"])).status_code
        == 200
    )
    executed = client.post(f"{RUNS}/{run_id}/execute", headers=_auth(admin_user))
    assert executed.status_code == 200, executed.text

    run = _run(db_session, run_id)
    props = _properties(db_session, target)
    assert run.approved_at is not None and run.executed_at is not None
    assert props["run_id"] == str(run.id)
    assert props["run_proposed_by"] == str(world["analyst"].id)
    assert props["run_proposed_at"] == run.created_at.isoformat()
    assert props["run_approved_by"] == str(world["authority"].id)
    assert props["run_approved_at"] == run.approved_at.isoformat()
    assert props["run_executed_by"] == str(admin_user.id)
    # The same people, by the names they go by.
    assert props["run_proposed_by_name"] == "analyst"
    assert props["run_approved_by_name"] == "authority"
    assert props["run_executed_by_name"] == "admin"
    # The run's executed_at is stamped when execution finishes; the effect
    # records the moment the effects applied, just before it.
    executed_at = datetime.fromisoformat(props["run_executed_at"])
    assert run.approved_at <= executed_at <= run.executed_at


def test_ungated_run_renders_no_approver(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    response = _create_type(
        client,
        admin_user,
        project,
        name="note_decision",
        properties={
            "signed_by": {"run": "approved_by"},
            "signed_by_name": {"run": "approved_by_name"},
            "noted_by": {"run": "executed_by"},
            "noted_by_name": {"run": "executed_by_name"},
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
    )
    assert response.status_code == 201, response.text
    target = _target(db_session, project)
    created = client.post(
        RUNS,
        headers=_auth(world["analyst"]),
        json={
            "operation_type_id": response.json()["id"],
            "target_entity_id": str(target.id),
        },
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    if created.json()["status"] != "succeeded":
        executed = client.post(f"{RUNS}/{run_id}/execute", headers=_auth(world["analyst"]))
        assert executed.status_code == 200, executed.text

    props = _properties(db_session, target)
    assert props["signed_by"] is None
    assert props["signed_by_name"] is None
    assert props["noted_by"] == str(world["analyst"].id)
    assert props["noted_by_name"] == "analyst"


def test_self_approval_is_still_refused_for_a_run_bound_sign_off(
    client: TestClient, db_session: Session, project: Project, admin_user: User, world
) -> None:
    op = _sign_decision_type(client, admin_user, project, {"signed_by": {"run": "approved_by"}})
    target = _target(db_session, project)

    # The authority may not sign their own proposal.
    own_run = _propose(client, world["authority"], op, target)
    refused = client.post(f"{RUNS}/{own_run}/approve", headers=_auth(world["authority"]))
    assert refused.status_code == 403, refused.text
    assert "self-approval" in refused.json()["detail"]

    # A proposer outside the decision-authority role may not approve either.
    analysts_run = _propose(client, world["analyst"], op, _target(db_session, project))
    outsider = client.post(f"{RUNS}/{analysts_run}/approve", headers=_auth(world["analyst"]))
    assert outsider.status_code == 403, outsider.text

    assert _run(db_session, own_run).status == "pending_approval"
    assert _run(db_session, own_run).approved_by is None
    assert _properties(db_session, target)["signed_by"] == "someone-else"


@pytest.mark.parametrize(
    "binding",
    [
        {"run": "status"},
        {"run": "parameters"},
        {"run": "__class__"},
        {"run": ""},
        {"run": ["approved_by"]},
        {"run": None},
    ],
)
def test_unknown_run_field_is_rejected_at_save(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    world,
    binding: dict[str, Any],
) -> None:
    response = _create_type(
        client,
        admin_user,
        project,
        name=f"bad_binding_{uuid.uuid4().hex[:6]}",
        properties={"signed_by": binding},
        approval_policy={"requires_approval": True},
    )
    assert response.status_code in {400, 409, 422}, response.text
    detail = str(response.json()["detail"])
    assert "effect_schema.effects[0].properties.signed_by.run" in detail
    assert "approved_by" in detail


def test_related_entity_items_bind_run_facts_but_not_parameters() -> None:
    from backend.modules.ontology.operations.effect_shapes import (
        _validate_related_item_map,
    )
    from backend.modules.ontology.operations.errors import OperationValidationError

    prefix = "effect_schema.effects[0].properties"
    _validate_related_item_map(
        {
            "noted_by": {"run": "executed_by_name"},
            "noted_at": {"now": True},
            "noted_in_run": {"operation_run_id": True},
            "text": {"item_field": "text"},
        },
        prefix=prefix,
    )
    for binding in (
        {"parameter": "note"},
        {"target_property": "status"},
        {"target_entity_id": True},
    ):
        with pytest.raises(OperationValidationError, match="cannot bind a parameter"):
            _validate_related_item_map({"noted_by": binding}, prefix=prefix)


def test_render_refuses_a_field_outside_the_allowlist() -> None:
    from backend.modules.ontology.operations.effects_context import _EffectContext
    from backend.modules.ontology.operations.effects_refs import _render_value
    from backend.modules.ontology.operations.errors import OperationValidationError

    run = OntologyOperationRun(
        project_id=uuid.uuid4(),
        operation_type_id=uuid.uuid4(),
        target_entity_id=uuid.uuid4(),
        status="executing",
    )
    context = _EffectContext(target=Entity(entity_type="decision_episode", canonical_name="x"))
    with pytest.raises(OperationValidationError, match="not one of"):
        _render_value({"run": "status"}, run, context)
    assert _render_value({"run": "id"}, run, context) == str(run.id)


@pytest.mark.parametrize(
    "effect_schema",
    [
        {"set_properties": {"signed_by": "nobody"}},
        {"effects": [{"kind": "update_target_properties", "property": {"signed_by": "nobody"}}]},
    ],
)
def test_operation_type_api_rejects_ignored_effect_configuration(
    client: TestClient, admin_user: User, project: Project, world, effect_schema
) -> None:
    response = client.post(
        "/api/ontology/operation-types",
        headers=_auth(admin_user),
        json={
            "project_id": str(project.id),
            "name": "invalid_effect",
            "display_name": "Invalid effect",
            "target_entity_type": "decision_episode",
            "effect_schema": effect_schema,
        },
    )
    assert response.status_code == 422, response.text
    assert "unknown keys" in response.text
