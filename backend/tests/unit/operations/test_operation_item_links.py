"""Collection effects link each item to further records named by id or key."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.registry.relationships import create_relationship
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
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations import (
    OperationValidationError,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.effect_validation import validate_effect_schema
from backend.modules.ontology.operations.effects_related_entities import (
    validate_reported_related_items,
)
from backend.modules.ontology.operations.model_view import normalize_effect
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    start_projection_run,
)
from backend.modules.project_branches.service import create_project_branch

pytestmark = pytest.mark.unit

_PART_LINK = {
    "relationship_type": "reserves_part",
    "entity_type": "part",
    "item_field": "part_number",
    "match": "property",
    "match_property": "part_number",
    "relationship_properties": {"quantity": {"item_field": "quantity"}},
}
_PERSON_LINK = {
    "relationship_type": "reserved_by",
    "entity_type": "person",
    "item_field": "requested_by_id",
    "match": "id",
}


def _effect(**overrides: Any) -> dict[str, Any]:
    effect = {
        "kind": "upsert_related_entities",
        "parameter": "reservations",
        "entity_type": "stock_reservation",
        "identity_field": "reservation_id",
        "canonical_name_field": "label",
        "properties": {"quantity": {"item_field": "quantity"}},
        "relationship_type": "reservation_for_lot",
        "direction": "related_to_target",
        "item_links": [_PART_LINK, _PERSON_LINK],
    }
    effect.update(overrides)
    return effect


def _register_types(session: Session, project: Project) -> None:
    def entity_type(name: str, stratum: str) -> EntityTypeDefinition:
        return EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.replace("_", " ").title(),
            stratum=stratum,
            operational_config=(
                {
                    "enabled": True,
                    "initial_state": "open",
                    "states": [{"name": "open", "display_name": "Open"}],
                }
                if stratum == STRATUM_OPERATIONAL
                else {}
            ),
        )

    def relationship_type(name: str, from_type: str, to_type: str) -> RelationshipTypeDefinition:
        return RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.replace("_", " ").title(),
            from_entity_type=from_type,
            to_entity_type=to_type,
            cardinality=CARDINALITY_MANY_TO_ONE,
            properties=[],
        )

    session.add_all(
        [
            entity_type("job_lot", STRATUM_OPERATIONAL),
            entity_type("stock_reservation", STRATUM_WORLD),
            entity_type("part", STRATUM_WORLD),
            entity_type("person", STRATUM_WORLD),
            relationship_type("reservation_for_lot", "stock_reservation", "job_lot"),
            relationship_type("reserves_part", "stock_reservation", "part"),
            relationship_type("reserved_by", "stock_reservation", "person"),
        ]
    )
    session.commit()


def _entity(session: Session, project: Project, entity_type: str, name: str, **props) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties=props,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _world(session: Session, project: Project) -> dict[str, Entity]:
    _register_types(session, project)
    return {
        "lot": _entity(session, project, "job_lot", "Lot 4471"),
        "bracket": _entity(session, project, "part", "Bracket", part_number="BR-100"),
        "hinge": _entity(session, project, "part", "Hinge", part_number="HG-220"),
        "planner": _entity(session, project, "person", "Dana Planner"),
    }


def _reservations(world: dict[str, Entity]) -> list[dict[str, Any]]:
    return [
        {
            "reservation_id": "R-1",
            "label": "Brackets for lot 4471",
            "quantity": 12,
            "part_number": "br-100",
            "requested_by_id": str(world["planner"].id),
        },
        {
            "reservation_id": "R-2",
            "label": "Hinges for lot 4471",
            "quantity": 4,
            "part_number": "HG-220",
            "requested_by_id": str(world["planner"].id),
        },
    ]


def _operation_type(session: Session, project: Project, admin_user, effect=None):
    return create_operation_type(
        session,
        project=project,
        name="reserve_stock",
        display_name="Reserve stock",
        target_entity_type="job_lot",
        parameter_schema={
            "type": "object",
            "required": ["reservations"],
            "properties": {"reservations": {"type": "array", "items": {"type": "object"}}},
        },
        allowed_source_states=["open"],
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        effect_schema={"version": 1, "effects": [effect or _effect()]},
        actor_id=admin_user.id,
    )


def _execute(session: Session, operation_type, target: Entity, admin_user, reservations):
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=target,
        parameters={"reservations": reservations},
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


def _links(session: Session, relationship_type: str) -> list[EntityRelationship]:
    return list(
        session.exec(
            select(EntityRelationship).where(
                EntityRelationship.relationship_type == relationship_type
            )
        ).all()
    )


def _reservation_entities(session: Session) -> list[Entity]:
    return list(session.exec(select(Entity).where(Entity.entity_type == "stock_reservation")).all())


def test_each_item_links_to_target_part_by_key_and_person_by_id(
    db_session: Session, project: Project, admin_user
) -> None:
    world = _world(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)

    run = _execute(db_session, operation_type, world["lot"], admin_user, _reservations(world))

    reservations = {row.canonical_name: row for row in _reservation_entities(db_session)}
    assert set(reservations) == {"Brackets for lot 4471", "Hinges for lot 4471"}
    assert {(r.from_entity_id, r.to_entity_id) for r in _links(db_session, "reserves_part")} == {
        (reservations["Brackets for lot 4471"].id, world["bracket"].id),
        (reservations["Hinges for lot 4471"].id, world["hinge"].id),
    }
    assert {(r.from_entity_id, r.to_entity_id) for r in _links(db_session, "reserved_by")} == {
        (reservation.id, world["planner"].id) for reservation in reservations.values()
    }
    assert {r.to_entity_id for r in _links(db_session, "reservation_for_lot")} == {world["lot"].id}
    part_link = next(
        r
        for r in _links(db_session, "reserves_part")
        if r.from_entity_id == reservations["Brackets for lot 4471"].id
    )
    assert part_link.properties["quantity"] == 12

    applied = run.result["graph_effects"]["applied"][0]["entities"]
    bracket_entry = next(row for row in applied if row["identity"] == "r-1")
    assert [(link["relationship_type"], link["entity_id"]) for link in bracket_entry["links"]] == [
        ("reserves_part", str(world["bracket"].id)),
        ("reserved_by", str(world["planner"].id)),
    ]


def test_linked_to_related_direction_points_the_link_at_the_new_record(
    db_session: Session, project: Project, admin_user
) -> None:
    world = _world(db_session, project)
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="assigned_reservation",
            display_name="Assigned reservation",
            from_entity_type="person",
            to_entity_type="stock_reservation",
            cardinality=CARDINALITY_MANY_TO_ONE,
            properties=[],
        )
    )
    db_session.commit()
    effect = _effect(
        item_links=[
            {
                **_PERSON_LINK,
                "relationship_type": "assigned_reservation",
                "direction": "linked_to_related",
            }
        ]
    )
    operation_type = _operation_type(db_session, project, admin_user, effect)

    _execute(db_session, operation_type, world["lot"], admin_user, _reservations(world)[:1])

    (reservation,) = _reservation_entities(db_session)
    (link,) = _links(db_session, "assigned_reservation")
    assert (link.from_entity_id, link.to_entity_id) == (world["planner"].id, reservation.id)


def test_rerun_reuses_links_including_a_hand_made_one(
    db_session: Session, project: Project, admin_user
) -> None:
    world = _world(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    _execute(db_session, operation_type, world["lot"], admin_user, _reservations(world)[:1])
    (reservation,) = _reservation_entities(db_session)
    (action_link,) = _links(db_session, "reserves_part")
    db_session.delete(action_link)
    db_session.commit()
    _, envelope = start_projection_run(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=reservation.id,
        projector_id="manual_test",
        write_scope=f"manual_test:{reservation.id}",
        actor_id=admin_user.id,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
    )
    manual = create_relationship(
        db_session,
        project_id=project.id,
        from_entity_id=reservation.id,
        to_entity_id=world["bracket"].id,
        relationship_type="reserves_part",
        properties={"note": "added by hand"},
        projection_envelope=envelope,
    )
    db_session.commit()

    updated = [dict(_reservations(world)[0], quantity=20)]
    _execute(db_session, operation_type, world["lot"], admin_user, updated)

    (part_link,) = _links(db_session, "reserves_part")
    assert part_link.id == manual.id
    assert part_link.review_status == REVIEW_STATUS_MANUAL_ASSERTED
    assert part_link.properties == {"note": "added by hand", "quantity": 20}
    assert len(_links(db_session, "reserved_by")) == 1
    assert len(_reservation_entities(db_session)) == 1


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda items, world: items[1].update(part_number="NOPE-1"),
            r"reservations\[1\]\.part_number: no part",
        ),
        (
            lambda items, world: items[1].update(requested_by_id="not-a-uuid"),
            r"reservations\[1\]\.requested_by_id must resolve to a UUID",
        ),
        (
            lambda items, world: items[1].update(requested_by_id=str(uuid.uuid4())),
            r"reservations\[1\]\.requested_by_id: person .* was not found",
        ),
        (
            lambda items, world: items[1].update(requested_by_id=str(world["bracket"].id)),
            r"is a part, not a person",
        ),
        (
            lambda items, world: items[1].pop("part_number"),
            r"reservations\[1\]\.part_number is required",
        ),
    ],
)
def test_unresolvable_link_fails_the_run_before_any_write(
    db_session: Session, project: Project, admin_user, mutate, message: str
) -> None:
    world = _world(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    items = _reservations(world)
    mutate(items, world)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=world["lot"],
        parameters={"reservations": items},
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

    assert _reservation_entities(db_session) == []
    assert _links(db_session, "reserves_part") == []
    assert _links(db_session, "reservation_for_lot") == []


def test_archived_linked_record_is_not_found(
    db_session: Session, project: Project, admin_user
) -> None:
    world = _world(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    world["planner"].archived_at = world["planner"].created_at
    db_session.add(world["planner"])
    db_session.commit()
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=world["lot"],
        parameters={"reservations": _reservations(world)},
        actor_id=admin_user.id,
        proposed_by_kind="managed_pipeline",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )

    with pytest.raises(OperationValidationError, match="was not found"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
    db_session.rollback()


def test_agent_report_rejects_missing_link_field() -> None:
    class _OperationType:
        effect_schema = {"version": 1, "effects": [_effect()]}

    with pytest.raises(OperationValidationError, match=r"reservations\[0\]\.requested_by_id"):
        validate_reported_related_items(
            _OperationType(),  # type: ignore[arg-type]
            {
                "reservations": [
                    {"reservation_id": "R-1", "label": "Brackets", "part_number": "BR-100"}
                ]
            },
        )


def test_branch_run_writes_links_on_the_branch_only(
    db_session: Session, project: Project, admin_user
) -> None:
    world = _world(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    branch = create_project_branch(
        db_session, project=project, name=f"Links {uuid.uuid4().hex}", actor_id=admin_user.id
    )
    db_session.commit()

    with project_branch_scope(branch.id):
        _execute(db_session, operation_type, world["lot"], admin_user, _reservations(world))
        branch_links = _links(db_session, "reserves_part")

    assert len(branch_links) == 2
    assert {row.project_branch_id for row in branch_links} == {branch.id}
    assert {row.to_entity_id for row in branch_links} == {world["bracket"].id, world["hinge"].id}
    live = [row for row in _links(db_session, "reserves_part") if row.project_branch_id is None]
    assert live == []


@pytest.mark.parametrize(
    ("item_links", "message"),
    [
        ([{**_PART_LINK, "entity_type": "person"}], "cannot end at 'person'"),
        ([{**_PART_LINK, "direction": "linked_to_related"}], "cannot start at 'part'"),
        ([{**_PART_LINK, "entity_type": "warehouse"}], "'warehouse' is not active"),
        ([{**_PART_LINK, "relationship_type": "missing_rel"}], "'missing_rel' is not active"),
        ([{**_PART_LINK, "extra": 1}], "unknown keys: extra"),
        (
            [{k: v for k, v in _PART_LINK.items() if k != "match_property"}],
            "match_property is required",
        ),
        ([{**_PERSON_LINK, "match_property": "email"}], "match_property applies only"),
        ([{**_PART_LINK, "match": "name"}], "match must be 'id' or 'property'"),
        ([_PART_LINK, _PART_LINK], "repeats relationship_type"),
        ([], "array of 1 to 16"),
        (
            [{**_PART_LINK, "relationship_properties": {"q": {"parameter": "x"}}}],
            "cannot bind a parameter or the target",
        ),
    ],
)
def test_effect_schema_rejects_invalid_item_links(
    db_session: Session, project: Project, item_links, message: str
) -> None:
    _register_types(db_session, project)

    with pytest.raises(OperationValidationError, match=message):
        validate_effect_schema(
            db_session,
            project=project,
            target_entity_type="job_lot",
            effect_schema={"version": 1, "effects": [_effect(item_links=item_links)]},
        )


def test_action_model_shows_each_item_link() -> None:
    effect = _effect()
    from backend.modules.ontology.operations.model_view import _item_link_effects

    normalized = normalize_effect(
        effect,
        action_target="job_lot",
        created_types={},
        rels_by_name={},
        types_by_state={},
        type_stratum={},
    )
    links = _item_link_effects(effect, normalized, {})

    assert [
        (
            link["relationship_type"],
            link["from_target"]["entity_type"],
            link["to_target"]["entity_type"],
        )
        for link in links
    ] == [
        ("reserves_part", "stock_reservation", "part"),
        ("reserved_by", "stock_reservation", "person"),
    ]


def test_run_refuses_a_link_whose_relationship_type_changed_after_authoring(
    db_session: Session, project: Project, admin_user
) -> None:
    world = _world(db_session, project)
    operation_type = _operation_type(db_session, project, admin_user)
    relationship = db_session.exec(
        select(RelationshipTypeDefinition).where(
            RelationshipTypeDefinition.project_id == project.id,
            RelationshipTypeDefinition.name == "reserves_part",
        )
    ).one()
    relationship.to_entity_type = "person"
    db_session.add(relationship)
    db_session.commit()
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=world["lot"],
        parameters={"reservations": _reservations(world)},
        actor_id=admin_user.id,
        proposed_by_kind="managed_pipeline",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )

    with pytest.raises(OperationValidationError, match="to_ref does not match"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
    db_session.rollback()

    assert _reservation_entities(db_session) == []
