"""Someone who can't see one field of a world record can still act on the record.

The hidden value stays hidden, and a run that would read or change it is refused.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import STRATUM_WORLD, EntityTypeDefinition
from backend.models.knowledge.ontology_operations import (
    OPERATION_ADAPTERS,
    OntologyObjectState,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_ONE,
    RelationshipTypeDefinition,
)
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.hidden_target_fields import hidden_fields_refuse
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.support.guest_access import define_dimension, grant_principal
from backend.tests.support.http_fixtures import _create_user, _token_for

pytestmark = [pytest.mark.contract, pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

HIDDEN = 731250
HIDDEN_ADDRESS = "seller-private@test.local"
REFUSED = "uses values on this record that you can't read"
EDITOR = BUILTIN_ROLE_CAPABILITIES["editor"]
_AUTO = {"requires_approval": False, "allow_auto_execute": True}
_LOG_SHOWING = [
    {
        "kind": "create_entity",
        "ref": "showing",
        "entity_type": "showing",
        "canonical_name": {"parameter": "title"},
        "properties": {"notes": {"parameter": "notes"}},
    },
    {
        "kind": "create_relationship",
        "relationship_type": "showing_of",
        "from_ref": "created:showing",
        "to_ref": "target",
    },
]


def _set(name: str, value: object) -> dict:
    return {"kind": "update_target_properties", "properties": {name: {"value": value}}}


@pytest.fixture
def homes(db_session: Session, project: Project, admin_user: User):
    agent = _create_user(db_session, email=f"agent-{uuid.uuid4().hex}@test.local")
    agent.tenant_id = project.tenant_id
    db_session.add(agent)
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=agent.id,
            role_id=role_id_for_key(db_session, key="editor", tenant_id=None),
        )
    )
    db_session.commit()
    with _as(project, admin_user):
        for name, properties in {
            "home": ["lowest_price", "list_price", "recipients", "recipient_email"],
            "showing": ["notes"],
        }.items():
            db_session.add(
                EntityTypeDefinition(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    name=name,
                    display_name=name.title(),
                    stratum=STRATUM_WORLD,
                    operational_config={},
                    properties=[
                        {
                            "name": key,
                            "type": "number" if key.endswith("price") else "string",
                        }
                        for key in properties
                    ],
                )
            )
        db_session.add(
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="showing_of",
                display_name="Showing of",
                from_entity_type="showing",
                to_entity_type="home",
                cardinality=CARDINALITY_MANY_TO_ONE,
                properties=[],
            )
        )
        home = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="home",
            canonical_name="Unit 4B",
            properties={
                "lowest_price": HIDDEN,
                "list_price": 750000,
                "recipients": [{"email": HIDDEN_ADDRESS}],
                "recipient_email": "front-desk@test.local",
            },
        )
        db_session.add(home)
        db_session.commit()
    keys = define_dimension(db_session, project, "listing", ["listing_agent"])
    for name in ["lowest_price", "recipients"]:
        _protect_property(db_session, keys, home, name, "listing_agent")
    with _as(project, admin_user) as principal:
        grant_principal(db_session, keys, principal, "listing_agent")
    db_session.commit()

    def action(name: str, effects: list[dict], **options):
        with _as(project, admin_user):
            operation = create_operation_type(
                db_session,
                project=project,
                name=name,
                display_name=name,
                target_entity_type="home",
                parameter_schema={
                    "type": "object",
                    "properties": {
                        key: {"type": "string"}
                        for key in ["title", "notes", "to", "subject", "body_text"]
                    },
                },
                approval_policy=options.pop("approval_policy", _AUTO),
                effect_schema={"version": 1, "effects": effects} if effects else None,
                actor_id=admin_user.id,
                **options,
            )
            db_session.commit()
            return operation

    def propose(operation, *, by=agent, **parameters):
        return create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=db_session.get(Entity, home.id),
            parameters=parameters,
            actor_id=by.id,
            caller_capabilities=EDITOR,
        )

    def run(operation, **parameters):
        proposed = propose(operation, **parameters)
        execute_operation_run(
            db_session, run=proposed, actor_id=agent.id, caller_capabilities=EDITOR
        )
        db_session.commit()
        db_session.refresh(proposed)
        return proposed

    return SimpleNamespace(agent=agent, home=home, action=action, propose=propose, run=run)


def _lowest_price(session: Session, home: Entity) -> object:
    return dict(session.get(Entity, home.id).properties or {}).get("lowest_price")


def test_someone_who_cannot_see_a_field_can_log_against_the_record(
    db_session: Session, project: Project, homes
):
    operation = homes.action("log_showing", _LOG_SHOWING)
    with _as(project, homes.agent):
        db_session.expire_all()
        assert _lowest_price(db_session, homes.home) is None
        run = homes.run(operation, title="Showing at 4B", notes="Loved the light")
        assert run.status == "succeeded", run.error
        showing = db_session.exec(select(Entity).where(Entity.entity_type == "showing")).one()
        assert showing.properties["notes"] == "Loved the light"
        link = db_session.exec(select(EntityRelationship)).one()
        assert (link.from_entity_id, link.to_entity_id) == (showing.id, homes.home.id)
        assert db_session.exec(select(OntologyObjectState)).all() == []
        disclosed = repr((run.result, run.error, run.policy_decision, run.parameters))
        assert str(HIDDEN) not in disclosed and HIDDEN_ADDRESS not in disclosed


def test_a_visible_field_can_still_be_changed(db_session: Session, project: Project, homes):
    operation = homes.action("reprice", [_set("list_price", 740000)])
    with _as(project, homes.agent):
        db_session.expire_all()
        run = homes.run(operation)
        assert run.status == "succeeded", run.error
        assert db_session.get(Entity, homes.home.id).properties["list_price"] == 740000


_USES_HIDDEN = {
    "changes it": _set("lowest_price", 1),
    "adjusts it": {
        "kind": "adjust_target_numeric_properties",
        "adjustments": {"lowest_price": 1},
    },
    "copies it": {
        "kind": "create_entity",
        "ref": "copy",
        "entity_type": "showing",
        "canonical_name": "Copy",
        "properties": {"notes": {"target_property": "lowest_price"}},
    },
    "follows it": {
        "kind": "update_entity",
        "entity_ref": "target_property_entity:lowest_price",
        "properties": {"notes": {"value": "seen"}},
    },
}


@pytest.mark.parametrize("use", _USES_HIDDEN)
def test_an_action_that_uses_the_hidden_field_is_refused_even_when_someone_else_approved_it(
    db_session: Session, project: Project, admin_user: User, homes, use
):
    operation = homes.action("use_lowest_price", [*_LOG_SHOWING, _USES_HIDDEN[use]])
    with _as(project, homes.agent):
        db_session.expire_all()
        with pytest.raises(OperationValidationError, match=REFUSED):
            homes.propose(operation, title="Showing")
    with _as(project, admin_user):
        db_session.expire_all()
        approved = homes.propose(operation, by=admin_user, title="Showing", notes="Never kept")
        db_session.commit()
    with _as(project, homes.agent):
        db_session.expire_all()
        with pytest.raises(OperationValidationError, match=REFUSED):
            execute_operation_run(
                db_session, run=approved, actor_id=homes.agent.id, caller_capabilities=EDITOR
            )
        assert db_session.exec(select(Entity).where(Entity.entity_type == "showing")).all() == []


def test_a_policy_that_reads_the_hidden_field_is_refused(
    db_session: Session, project: Project, homes
):
    operation = homes.action(
        "log_priced_showing",
        _LOG_SHOWING,
        approval_policy={**_AUTO, "required_target_properties": ["lowest_price"]},
    )
    with _as(project, homes.agent):
        db_session.expire_all()
        with pytest.raises(OperationValidationError, match=REFUSED):
            homes.propose(operation, title="Showing")


def test_an_email_that_could_fall_through_a_hidden_recipient_is_refused(
    db_session: Session, project: Project, homes
):
    operation = homes.action("email_home", [], execution_adapter="email")
    with _as(project, homes.agent):
        db_session.expire_all()
        with pytest.raises(OperationValidationError, match=REFUSED):
            homes.propose(operation, subject="Showing", body_text="Tomorrow at noon")


@pytest.mark.parametrize("adapter", OPERATION_ADAPTERS)
def test_only_adapters_that_never_read_the_record_run_beside_a_hidden_field(adapter):
    operation = OntologyOperationTypeDefinition(
        execution_adapter=adapter, approval_policy={}, effect_schema={"effects": _LOG_SHOWING}
    )
    assert hidden_fields_refuse(operation, {"lowest_price"}) is (
        adapter not in {"noop", "notification", "webhook", "connector_write"}
    )
    assert hidden_fields_refuse(operation, set()) is False


def test_the_record_and_the_map_offer_exactly_the_actions_that_run(
    client: TestClient, db_session: Session, project: Project, homes
):
    refused = homes.action("change_lowest_price", [_set("lowest_price", 1)])
    body = {"project_id": str(project.id), "entity_ids": [str(homes.home.id)]}
    client.headers["Authorization"] = f"Bearer {_token_for(homes.agent)}"

    def on_map() -> list[str]:
        response = client.post("/api/network/geo/object-states?actions_only=true", json=body)
        assert response.status_code == 200, response.text
        return response.json()["actionable_entity_ids"]

    assert on_map() == []
    allowed = homes.action("log_showing", _LOG_SHOWING)
    assert on_map() == [str(homes.home.id)]
    response = client.get(
        f"/api/ontology/entities/{homes.home.id}/operations",
        params={"project_id": str(project.id)},
    )
    assert response.status_code == 200, response.text
    offered = {row["id"] for row in response.json()["operation_types"]}
    assert offered == {str(allowed.id)} and str(refused.id) not in offered
