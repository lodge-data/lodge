"""Effects that record who acted by name: ``{"run": "<person>_by_name"}``.

A sign-off, escalation or note written by an operation names the person behind
the run, read inside the run's own tenant, and the same run's facts render on
every item an ``upsert_related_entities`` effect writes.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event as sa_event
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.effects_context import _EffectContext
from backend.modules.ontology.operations.effects_refs import _render_value
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.tenants.service import create_tenant
from backend.tests.conftest import _create_user
from backend.tests.unit.ontology.test_operation_related_entity_collection import (
    _CONTACTS,
    _EFFECT,
    _parish,
    _register_types,
)

pytestmark = pytest.mark.unit

_NAMES = {"run": "proposed_by_name"}, {"run": "approved_by_name"}, {"run": "executed_by_name"}


def _user(db_session: Session, email: str, *, tenant_id: uuid.UUID | None, name: str) -> User:
    user = _create_user(db_session, email=email)
    user.tenant_id = tenant_id
    user.display_name = name
    db_session.add(user)
    db_session.commit()
    return user


def _run(project: Project, **people: uuid.UUID | None) -> OntologyOperationRun:
    return OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_type_id=uuid.uuid4(),
        target_entity_id=uuid.uuid4(),
        status="executing",
        **people,
    )


def _context(db_session: Session | None) -> _EffectContext:
    return _EffectContext(
        target=Entity(entity_type="decision_episode", canonical_name="Decision"),
        session=db_session,
    )


def test_names_render_inside_the_run_tenant_in_one_query(
    db_session: Session, project: Project
) -> None:
    colleague = _user(db_session, "dana@test.local", tenant_id=project.tenant_id, name="Dana Reyes")
    elsewhere = create_tenant(db_session, name="Elsewhere", slug="elsewhere")
    stranger = _user(db_session, "eve@elsewhere.test", tenant_id=elsewhere.id, name="Eve")
    platform = _user(db_session, "ops@test.local", tenant_id=None, name="Platform Ops")
    run = _run(project, proposed_by=colleague.id, approved_by=stranger.id, executed_by=platform.id)
    context = _context(db_session)

    user_reads: list[str] = []

    def count_user_reads(_conn, _cursor, statement, *_args):
        if "FROM users" in statement:
            user_reads.append(statement)

    engine = db_session.get_bind()
    sa_event.listen(engine, "before_cursor_execute", count_user_reads)
    try:
        rendered = [_render_value(binding, run, context) for binding in _NAMES * 3]
    finally:
        sa_event.remove(engine, "before_cursor_execute", count_user_reads)

    # Someone from another tenant is never named, whatever the run row says.
    assert rendered[:3] == ["Dana Reyes", None, "Platform Ops"]
    assert rendered[3:] == rendered[:3] * 2
    assert len(user_reads) == 1, user_reads


def test_names_are_none_for_nobody_a_missing_account_or_an_unset_name(
    db_session: Session, project: Project
) -> None:
    nameless = _user(db_session, "blank@test.local", tenant_id=project.tenant_id, name="  ")
    run = _run(project, proposed_by=uuid.uuid4(), approved_by=None, executed_by=nameless.id)

    assert [_render_value(binding, run, _context(db_session)) for binding in _NAMES] == [
        None,
        None,
        None,
    ]


def test_name_bindings_need_a_governed_session(project: Project) -> None:
    run = _run(project, executed_by=uuid.uuid4())

    with pytest.raises(OperationValidationError, match="governed session"):
        _render_value({"run": "executed_by_name"}, run, _context(None))
    # A run that names nobody needs no read.
    assert _render_value({"run": "approved_by_name"}, run, _context(None)) is None


def test_each_related_item_records_who_wrote_it_and_when(
    db_session: Session, project: Project, admin_user: User
) -> None:
    _register_types(db_session, project)
    parish = _parish(db_session, project)
    effect = {
        **_EFFECT,
        "properties": {
            **_EFFECT["properties"],
            "noted_by": {"run": "executed_by"},
            "noted_by_name": {"run": "executed_by_name"},
            "noted_at": {"now": True},
        },
        "relationship_properties": {
            **_EFFECT["relationship_properties"],
            "recorded_by_name": {"run": "proposed_by_name"},
            "recorded_in_run": {"run": "id"},
        },
    }
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="note_parish_contacts",
        display_name="Note parish contacts",
        target_entity_type="parish",
        parameter_schema={
            "type": "object",
            "required": ["contacts"],
            "properties": {"contacts": {"type": "array", "items": {"type": "object"}}},
        },
        allowed_source_states=["unprofiled", "profiled"],
        resulting_state="profiled",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        effect_schema={"version": 1, "effects": [effect]},
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=parish,
        parameters={"contacts": _CONTACTS},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()

    people = list(db_session.exec(select(Entity).where(Entity.entity_type == "person")).all())
    assert len(people) == 2
    assert {person.properties["noted_by"] for person in people} == {str(admin_user.id)}
    assert {person.properties["noted_by_name"] for person in people} == {"admin"}
    # Every item records the one instant the effects applied.
    assert len({person.properties["noted_at"] for person in people}) == 1
    edges = list(
        db_session.exec(
            select(EntityRelationship).where(
                EntityRelationship.relationship_type == "staff_member_of"
            )
        ).all()
    )
    assert len(edges) == 2
    assert {edge.properties["recorded_by_name"] for edge in edges} == {"admin"}
    assert {edge.properties["recorded_in_run"] for edge in edges} == {str(run.id)}


def test_each_item_link_records_who_linked_it_and_when(
    db_session: Session, project: Project, admin_user: User
) -> None:
    from backend.tests.unit.operations.test_operation_item_links import (
        _PART_LINK,
        _effect,
        _execute,
        _operation_type,
        _reservations,
        _world,
    )

    world = _world(db_session, project)
    part_link = {
        **_PART_LINK,
        "relationship_properties": {
            **_PART_LINK["relationship_properties"],
            "linked_by_name": {"run": "executed_by_name"},
            "linked_at": {"now": True},
            "linked_in_run": {"operation_run_id": True},
        },
    }
    operation_type = _operation_type(
        db_session, project, admin_user, effect=_effect(item_links=[part_link])
    )
    run = _execute(db_session, operation_type, world["lot"], admin_user, _reservations(world))

    edges = list(
        db_session.exec(
            select(EntityRelationship).where(
                EntityRelationship.relationship_type == "reserves_part"
            )
        ).all()
    )
    assert len(edges) == 2
    assert {edge.properties["quantity"] for edge in edges} == {12, 4}
    assert {edge.properties["linked_by_name"] for edge in edges} == {"admin"}
    assert {edge.properties["linked_in_run"] for edge in edges} == {str(run.id)}
    # Every link records the one instant the effects applied.
    assert len({edge.properties["linked_at"] for edge in edges}) == 1
