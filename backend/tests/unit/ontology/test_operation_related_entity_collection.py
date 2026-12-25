"""Governed collection effects persist researched contacts as ontology facts."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.branch_scope import project_branch_scope as ontology_project_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_ONE,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    OperationValidationError,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.effect_validation import validate_effect_schema
from backend.modules.project_branches.service import create_project_branch

pytestmark = pytest.mark.unit

_CONTACTS = [
    {
        "name": "Fr. Daniel Ortiz",
        "email": "dortiz@example.org",
        "role": "Pastor",
        "source_url": "https://example.org/staff",
        "evidence": "Official staff directory lists Fr. Ortiz and his direct email.",
    },
    {
        "name": "Jordan Lee",
        "email": "jlee@example.org",
        "role": "Principal",
        "source_url": "https://example.org/school/staff",
        "evidence": "Official school directory lists Jordan Lee as principal.",
    },
]

_EFFECT = {
    "kind": "upsert_related_entities",
    "parameter": "contacts",
    "entity_type": "person",
    "identity_field": "email",
    "identity_property": "email",
    "canonical_name_field": "name",
    "required_item_fields": ["role", "source_url", "evidence"],
    "properties": {
        "email": {"item_field": "email"},
        "role": {"item_field": "role"},
        "source_url": {"item_field": "source_url"},
        "evidence": {"item_field": "evidence"},
    },
    "relationship_type": "staff_member_of",
    "direction": "related_to_target",
    "relationship_properties": {
        "role": {"item_field": "role"},
        "source_url": {"item_field": "source_url"},
    },
}


def _schema() -> dict:
    return {"version": 1, "effects": [_EFFECT]}


def _register_types(session: Session, project: Project) -> None:
    session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="parish",
                display_name="Parish",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "unprofiled",
                    "states": [
                        {"name": "unprofiled", "display_name": "Unprofiled"},
                        {"name": "profiled", "display_name": "Profiled"},
                    ],
                },
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="person",
                display_name="Person",
                stratum=STRATUM_WORLD,
                operational_config={},
            ),
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="staff_member_of",
                display_name="Staff member of",
                from_entity_type="person",
                to_entity_type="parish",
                cardinality=CARDINALITY_MANY_TO_ONE,
                properties=[],
            ),
        ]
    )
    session.commit()


def _parish(
    session: Session,
    project: Project,
    *,
    project_branch_id: uuid.UUID | None = None,
) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="parish",
        canonical_name="St. Example Parish",
        properties={"website": "https://example.org"},
        project_branch_id=project_branch_id,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _operation_type(session: Session, project: Project, admin_user):
    return create_operation_type(
        session,
        project=project,
        name="profile_parish_contacts",
        display_name="Profile parish contacts",
        target_entity_type="parish",
        parameter_schema={
            "type": "object",
            "required": ["contacts"],
            "properties": {"contacts": {"type": "array", "items": {"type": "object"}}},
        },
        allowed_source_states=["unprofiled", "profiled"],
        resulting_state="profiled",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        effect_schema=_schema(),
        actor_id=admin_user.id,
    )


def _execute(session: Session, operation_type, parish: Entity, admin_user, contacts):
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=parish,
        parameters={"contacts": contacts},
        actor_id=admin_user.id,
        proposed_by_kind="managed_pipeline",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    session.refresh(run)
    return run


def _staff_relationships(session: Session) -> list[EntityRelationship]:
    return list(
        session.exec(
            select(EntityRelationship).where(
                EntityRelationship.relationship_type == "staff_member_of"
            )
        ).all()
    )


def _branch_id(session: Session, project: Project, admin_user) -> uuid.UUID:
    branch = create_project_branch(
        session,
        project=project,
        name=f"Contact test {uuid.uuid4().hex}",
        actor_id=admin_user.id,
    )
    session.commit()
    return branch.id


def test_collection_effect_creates_every_contact_and_relationship(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _register_types(db_session, project)
    parish = _parish(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)

    run = _execute(db_session, operation_type, parish, admin_user, _CONTACTS)

    people = list(db_session.exec(select(Entity).where(Entity.entity_type == "person")).all())
    assert {(person.canonical_name, person.properties["email"]) for person in people} == {
        ("Fr. Daniel Ortiz", "dortiz@example.org"),
        ("Jordan Lee", "jlee@example.org"),
    }
    relationships = _staff_relationships(db_session)
    assert len(relationships) == 2
    assert {row.from_entity_id for row in relationships} == {person.id for person in people}
    assert {row.to_entity_id for row in relationships} == {parish.id}
    effect = run.result["graph_effects"]["applied"][0]
    assert effect["entity_count"] == 2
    assert {row["entity_id"] for row in effect["entities"]} == {str(person.id) for person in people}


def test_collection_effect_reuses_identity_without_duplicate_people_or_edges(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _register_types(db_session, project)
    parish = _parish(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    _execute(db_session, operation_type, parish, admin_user, _CONTACTS)

    updated = [dict(contact) for contact in _CONTACTS]
    updated[0]["role"] = "Pastor and moderator"
    second = _execute(db_session, operation_type, parish, admin_user, updated)

    people = list(db_session.exec(select(Entity).where(Entity.entity_type == "person")).all())
    relationships = _staff_relationships(db_session)
    assert len(people) == 2
    assert len(relationships) == 2
    pastor = next(person for person in people if person.properties["email"] == "dortiz@example.org")
    assert "Pastor and moderator" in pastor.properties["role"]
    assert all(
        row["reused"] is True for row in second.result["graph_effects"]["applied"][0]["entities"]
    )


def test_collection_effect_accepts_genuine_best_effort_single_contact(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _register_types(db_session, project)
    parish = _parish(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)

    run = _execute(db_session, operation_type, parish, admin_user, [_CONTACTS[0]])

    assert run.status == "succeeded"
    assert run.result["graph_effects"]["applied"][0]["entity_count"] == 1


@pytest.mark.parametrize(
    ("contacts", "message"),
    [
        ([], "must be a non-empty array"),
        ([{"name": "No evidence", "email": "person@example.org"}], "missing required fields"),
        ([_CONTACTS[0], dict(_CONTACTS[0])], "duplicates identity"),
    ],
)
def test_collection_effect_rejects_incomplete_or_duplicate_contacts_before_writes(
    db_session: Session,
    project: Project,
    admin_user,
    contacts,
    message: str,
) -> None:
    _register_types(db_session, project)
    parish = _parish(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=parish,
        parameters={"contacts": contacts},
        actor_id=admin_user.id,
        proposed_by_kind="managed_pipeline",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )

    with pytest.raises(OperationValidationError, match=message):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
    db_session.rollback()

    assert list(db_session.exec(select(Entity).where(Entity.entity_type == "person")).all()) == []
    assert _staff_relationships(db_session) == []


def test_branch_copies_live_person_without_mutating_live_properties(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _register_types(db_session, project)
    parish = _parish(db_session, project)
    live_person = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Fr. Daniel Ortiz",
        properties={"email": "dortiz@example.org", "role": "Pastor"},
    )
    db_session.add(live_person)
    db_session.commit()
    db_session.refresh(live_person)
    operation_type = _operation_type(db_session, project, admin_user)
    scope_id = _branch_id(db_session, project, admin_user)

    changed = [dict(_CONTACTS[0], role="Temporary sandbox role")]
    with ontology_project_branch_scope(scope_id):
        run = _execute(db_session, operation_type, parish, admin_user, changed)

    db_session.refresh(live_person)
    assert live_person.properties["role"] == "Pastor"
    effect = run.result["graph_effects"]["applied"][0]["entities"][0]
    assert effect["entity_id"] != str(live_person.id)
    with ontology_project_branch_scope(scope_id):
        branch_person = db_session.get(Entity, uuid.UUID(effect["entity_id"]))
        relationship = _staff_relationships(db_session)[0]
    assert branch_person is not None
    assert branch_person.project_branch_id == scope_id
    assert "Temporary sandbox role" in branch_person.properties["role"]
    assert relationship.project_branch_id == scope_id


def test_effect_schema_rejects_relationship_direction_mismatch(
    db_session: Session,
    project: Project,
) -> None:
    _register_types(db_session, project)
    invalid = dict(_EFFECT, direction="target_to_related")

    with pytest.raises(OperationValidationError, match="relationship source type"):
        validate_effect_schema(
            db_session,
            project=project,
            target_entity_type="parish",
            effect_schema={"version": 1, "effects": [invalid]},
        )


def test_effect_schema_rejects_ambiguous_item_selector(
    db_session: Session,
    project: Project,
) -> None:
    _register_types(db_session, project)
    invalid = dict(
        _EFFECT,
        properties={"email": {"item_field": "email", "value": "fixed@example.org"}},
    )

    with pytest.raises(OperationValidationError, match="both item_field and value"):
        validate_effect_schema(
            db_session,
            project=project,
            target_entity_type="parish",
            effect_schema={"version": 1, "effects": [invalid]},
        )


def test_collection_effect_enforces_configured_bound(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _register_types(db_session, project)
    parish = _parish(db_session, project)
    bounded_effect = {**_EFFECT, "max_items": 1}
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="bounded_contact_profile",
        display_name="Bounded contact profile",
        target_entity_type="parish",
        parameter_schema={"type": "object"},
        allowed_source_states=["unprofiled"],
        resulting_state="profiled",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        effect_schema={"version": 1, "effects": [bounded_effect]},
        actor_id=admin_user.id,
    )

    with pytest.raises(OperationValidationError, match="exceeds max_items=1"):
        _execute(db_session, operation_type, parish, admin_user, _CONTACTS)


def test_collection_effect_refreshes_network_projection(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    _register_types(db_session, project)
    parish = _parish(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    baseline_calls: list[dict] = []
    recompute_calls: list[dict] = []
    monkeypatch.setattr(
        "backend.modules.ontology.identity_resolution.revisions."
        "revisions_lifecycle_ops.ensure_baseline_entity_graph_revision",
        lambda session, **kwargs: baseline_calls.append(kwargs),
    )
    monkeypatch.setattr(
        "backend.modules.asset_graph.assets.network_graph_projection."
        "enqueue_network_projection_recompute",
        lambda session, **kwargs: recompute_calls.append(kwargs),
    )

    _execute(db_session, operation_type, parish, admin_user, _CONTACTS)

    # A live run that created entities/relationships must invalidate the
    # precomputed network projection so the new nodes and edges render.
    assert baseline_calls == [{"tenant_id": project.tenant_id, "project_id": project.id}]
    assert len(recompute_calls) == 1
    assert recompute_calls[0]["source"] == "ontology_operation_effects"
    assert recompute_calls[0]["project"].id == project.id


def test_branch_collection_effect_refreshes_projection(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    _register_types(db_session, project)
    scope_id = _branch_id(db_session, project, admin_user)
    refresh_calls: list[uuid.UUID] = []
    monkeypatch.setattr(
        "backend.modules.ontology.operations.effects._refresh_network_projection",
        lambda session, run: refresh_calls.append(run.id),
    )

    with ontology_project_branch_scope(scope_id):
        parish = _parish(db_session, project, project_branch_id=scope_id)
        operation_type = _operation_type(db_session, project, admin_user)
        _execute(db_session, operation_type, parish, admin_user, _CONTACTS)

    assert len(refresh_calls) == 1
