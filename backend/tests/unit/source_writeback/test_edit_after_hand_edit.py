"""An operation that meets a person's hand edit: Lodge and the source stay equal.

A person's later decision replaces the hand edit, in Lodge and in the sheet,
and the next sync keeps it. An automation's value changes neither, and its run
says so.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlmodel import col, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.modules.ontology.entity_profiles.service import (
    get_entity_profile,
    update_entity_profile_overrides,
)
from backend.modules.ontology.operations import (
    OperationValidationError,
    approve_operation_run,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.person_decision import (
    COMPUTED_PARAMETERS_KEY,
    PersonDecision,
    person_decisions,
    record_person_decision,
)
from backend.modules.ontology.operations.run_edits import update_operation_run_parameters
from backend.modules.ontology.source_writeback.scope import note_manual_edit
from backend.tests.unit.source_writeback import sheet_world
from backend.tests.unit.source_writeback.sheet_world import World, sheet_world_fixture  # noqa: F401

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")

PROPOSE = frozenset(
    {
        "operation.run.propose",
        "operation.run.approve",
        "operation.run.execute",
        "ontology.data.write",
    }
)


def _seed(world: World) -> Any:
    values = ["A1", "Tovin Hall", "Logged", "fast"]
    world.sheet.put(3, values)
    world.rows[world.sheet_table.id] = [world.sheet_row(3, values)]
    mapping = sheet_world.mapping(world.session, world.project, world.sheet_table)
    sheet_world.materialize(world, mapping)
    return mapping


def _hand_edit(world: World, person: Any, **properties: Any) -> None:
    """What the record page does: the override, then the source cells."""
    entity = sheet_world.site(world)
    previous = dict(entity.properties)
    update_entity_profile_overrides(
        world.session, entity, authority="system", actor_id=person.id, properties=properties
    )
    note_manual_edit(
        world.session,
        entity,
        flat=properties,
        dated={},
        previous=previous,
        actor_id=person.id,
    )
    world.session.commit()


def _operation(
    world: World, person: Any, effects: list[dict[str, Any]], *, approval: bool = False
) -> Any:
    return create_operation_type(
        world.session,
        project=world.project,
        name=f"edit_{uuid.uuid4().hex[:8]}",
        display_name="Edit site",
        target_entity_type="site",
        parameter_schema={
            "type": "object",
            "additionalProperties": True,
            "properties": {"notes": {"type": "string"}},
        },
        approval_policy={"requires_approval": approval, "allow_auto_execute": not approval},
        effect_schema={"version": 1, "effects": effects},
        actor_id=person.id,
    )


def _set(*names: str) -> list[dict[str, Any]]:
    return [
        {
            "kind": "update_target_properties",
            "properties": {name: {"parameter": name} for name in names},
        }
    ]


def _run(
    world: World,
    person: Any,
    parameters: dict[str, Any],
    *,
    by_person: bool,
    effects: list[dict[str, Any]] | None = None,
) -> OntologyOperationRun:
    run = create_operation_run(
        world.session,
        operation_type=_operation(world, person, effects or _set(*parameters)),
        target_entity=sheet_world.site(world),
        parameters=parameters,
        actor_id=person.id,
        caller_capabilities=PROPOSE,
        by_person=by_person,
    )
    execute_operation_run(
        world.session, run=run, actor_id=person.id, caller_capabilities=PROPOSE, by_person=by_person
    )
    world.session.commit()
    return run


def _sync(world: World, mapping: Any) -> None:
    values = [world.sheet.cell(3, column) for column in sheet_world.SHEET_COLUMNS]
    world.rows[world.sheet_table.id] = [world.sheet_row(3, values)]
    sheet_world.materialize(world, mapping)


def _notes(world: World) -> tuple[Any, Any]:
    """The value in Lodge and the value in the sheet."""
    return sheet_world.site(world).properties["notes"], world.sheet.cell(3, "notes")


def _human_row(world: World, name: str = "notes") -> dict[str, Any]:
    entity = sheet_world.site(world)
    return world.session.exec(
        select(OntologyEntityContribution.entity_properties).where(
            OntologyEntityContribution.source_asset_id == entity.id,
            OntologyEntityContribution.source_asset_kind == "human_edit",
            col(OntologyEntityContribution.contribution_key) == f"property:{name}",
        )
    ).one()


def test_a_persons_edit_in_an_app_replaces_an_earlier_hand_edit(
    world: World, admin_user: Any
) -> None:
    mapping = _seed(world)
    _hand_edit(world, admin_user, notes="12000")
    assert _notes(world) == ("12000", "12000")

    run = _run(world, admin_user, {"notes": "12500"}, by_person=True)

    assert _notes(world) == ("12500", "12500")
    # First over the rows read before the edit, then over the synced sheet.
    sheet_world.materialize(world, mapping)
    assert _notes(world) == ("12500", "12500")
    _sync(world, mapping)
    assert _notes(world) == ("12500", "12500")

    assert "not_applied" not in run.result
    [replaced] = run.result["replaced_hand_edits"]
    assert replaced["property"] == "notes"
    assert replaced["previous_value"] == "12000"
    assert replaced["edited_by"] == str(admin_user.id)
    kept = _human_row(world)
    assert kept["value"] == "12500"
    assert kept["operation_run_id"] == str(run.id)
    assert kept["replaced"]["value"] == "12000"
    assert kept["replaced"]["actor_id"] == str(admin_user.id)
    assert kept["replaced"]["at"]


def test_an_automation_changes_neither_and_says_so(world: World, admin_user: Any) -> None:
    mapping = _seed(world)
    _hand_edit(world, admin_user, notes="12000")

    # The same user's name, but no person's session behind it.
    run = _run(world, admin_user, {"notes": "12500"}, by_person=False)

    assert _notes(world) == ("12000", "12000")
    assert run.status == "succeeded"
    assert "source_writeback" not in run.result
    [kept] = run.result["not_applied"]
    assert (kept["property"], kept["value"], kept["reason"]) == ("notes", "12500", "hand_edit")
    assert "was not changed" in kept["message"]
    [effect] = run.result["graph_effects"]["applied"]
    assert effect["properties"] == {}
    assert effect["not_applied"] == ["notes"]
    _sync(world, mapping)
    assert _notes(world) == ("12000", "12000")


def test_an_automation_writes_what_no_hand_edit_holds(world: World, admin_user: Any) -> None:
    mapping = _seed(world)
    _hand_edit(world, admin_user, notes="12000")
    _sync(world, mapping)

    run = _run(world, admin_user, {"notes": "12500", "stage": "Scheduled"}, by_person=False)

    assert _notes(world) == ("12000", "12000")
    assert sheet_world.site(world).properties["stage"] == "Scheduled"
    assert world.sheet.cell(3, "stage") == "Scheduled"
    assert [item["property"] for item in run.result["source_writeback"]] == ["stage"]
    assert [item["property"] for item in run.result["not_applied"]] == ["notes"]
    _sync(world, mapping)
    assert _notes(world) == ("12000", "12000")
    assert sheet_world.site(world).properties["stage"] == "Scheduled"


def test_a_repeated_automation_value_equal_to_the_hand_edit_is_not_reported(
    world: World, admin_user: Any
) -> None:
    _seed(world)
    _hand_edit(world, admin_user, notes="12000")

    run = _run(world, admin_user, {"notes": "12000"}, by_person=False)

    assert _notes(world) == ("12000", "12000")
    assert "not_applied" not in run.result


def test_a_hand_edit_made_after_the_decision_stands(world: World, admin_user: Any) -> None:
    _seed(world)
    run = create_operation_run(
        world.session,
        operation_type=_operation(world, admin_user, _set("notes"), approval=True),
        target_entity=sheet_world.site(world),
        parameters={"notes": "12500"},
        actor_id=admin_user.id,
        caller_capabilities=PROPOSE,
        by_person=True,
    )
    _hand_edit(world, admin_user, notes="13000")
    # Approved and executed by a program: the person's word is the proposal.
    approve_operation_run(
        world.session, run=run, actor_id=admin_user.id, caller_capabilities=PROPOSE
    )
    execute_operation_run(
        world.session, run=run, actor_id=admin_user.id, caller_capabilities=PROPOSE
    )

    assert _notes(world) == ("13000", "13000")
    assert run.result["not_applied"][0]["reason"] == "hand_edit"


def test_a_persons_approval_of_an_automations_proposal_is_their_decision(
    world: World, admin_user: Any
) -> None:
    _seed(world)
    _hand_edit(world, admin_user, notes="12000")
    run = create_operation_run(
        world.session,
        operation_type=_operation(world, admin_user, _set("notes"), approval=True),
        target_entity=sheet_world.site(world),
        parameters={"notes": "12500"},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=PROPOSE,
    )
    approve_operation_run(
        world.session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=PROPOSE,
        by_person=True,
    )
    execute_operation_run(
        world.session, run=run, actor_id=admin_user.id, caller_capabilities=PROPOSE
    )

    assert _notes(world) == ("12500", "12500")


def test_a_program_editing_a_persons_proposal_withdraws_their_decision(
    world: World, admin_user: Any
) -> None:
    _seed(world)
    run = create_operation_run(
        world.session,
        operation_type=_operation(world, admin_user, _set("notes"), approval=True),
        target_entity=sheet_world.site(world),
        parameters={"notes": "12500"},
        actor_id=admin_user.id,
        caller_capabilities=PROPOSE,
        by_person=True,
    )
    bindings = {"notes": {"parameter": "notes"}}
    assert set(person_decisions(run, bindings)) == {"notes"}

    update_operation_run_parameters(
        world.session,
        run=run,
        parameters={"notes": "1"},
        actor_id=admin_user.id,
        caller_capabilities=PROPOSE,
    )

    assert person_decisions(run, bindings) == {}


def test_a_refused_source_write_keeps_the_hand_edit(world: World, admin_user: Any) -> None:
    _seed(world)
    _hand_edit(world, admin_user, notes="12000")
    world.sheet.put(3, ["A1", "Tovin Hall", "Logged", "changed in the sheet"])

    with pytest.raises(Exception, match="changed in the sheet"):
        _run(world, admin_user, {"notes": "12500"}, by_person=True)

    world.session.commit()
    assert _notes(world) == ("12000", "changed in the sheet")
    assert _human_row(world)["value"] == "12000"
    profile = get_entity_profile(world.session, sheet_world.site(world).id)
    assert profile is not None
    assert profile.user_overrides["properties"] == {"notes": "12000"}


def test_a_dated_value_older_than_the_history_is_kept_out_of_the_source(
    world: World, admin_user: Any
) -> None:
    mapping = _seed(world)
    _run(world, admin_user, {"stage": "Scheduled"}, by_person=True)
    long_ago = (utcnow() - timedelta(days=400)).isoformat()
    effects = [
        {
            "kind": "update_target_properties",
            "properties": {
                "stage": {"value": {"parameter": "stage"}, "valid_from": {"parameter": "since"}}
            },
        }
    ]

    run = _run(
        world,
        admin_user,
        {"stage": "Scouted", "since": long_ago},
        by_person=True,
        effects=effects,
    )

    assert sheet_world.site(world).properties["stage"] == "Scheduled"
    assert world.sheet.cell(3, "stage") == "Scheduled"
    assert [item["reason"] for item in run.result["not_applied"]] == ["not_current"]
    _sync(world, mapping)
    assert sheet_world.site(world).properties["stage"] == "Scheduled"


def _teammate(world: World, notes: str) -> Entity:
    other = Entity(
        tenant_id=world.project.tenant_id,
        project_id=world.project.id,
        entity_type="site",
        canonical_name="Alex Poe",
        properties={"notes": notes},
    )
    world.session.add(other)
    world.session.commit()
    return other


def _swap() -> list[dict[str, Any]]:
    return [
        {
            "kind": "swap_entity_properties",
            "entity_ref": "param:other",
            "properties": ["notes"],
        }
    ]


def test_a_swap_never_moves_only_one_side(world: World, admin_user: Any) -> None:
    _seed(world)
    _hand_edit(world, admin_user, notes="12000")
    other = _teammate(world, "slow")

    with pytest.raises(OperationValidationError, match="'notes'"):
        _run(world, admin_user, {"other": str(other.id)}, by_person=False, effects=_swap())
    world.session.commit()
    world.session.refresh(other)
    assert _notes(world) == ("12000", "12000")
    assert other.properties["notes"] == "slow"

    _run(world, admin_user, {"other": str(other.id)}, by_person=True, effects=_swap())
    world.session.refresh(other)
    assert _notes(world) == ("slow", "slow")
    assert other.properties["notes"] == "12000"


def _upsert() -> list[dict[str, Any]]:
    return [
        {
            "kind": "upsert_related_entities",
            "parameter": "people",
            "entity_type": "site",
            "identity_field": "key",
            "identity_property": "code",
            "canonical_name_field": "name",
            "relationship_type": "knows",
            "properties": {"notes": {"item_field": "notes"}},
        }
    ]


@pytest.mark.parametrize("by_person", [True, False])
def test_a_reused_related_record_and_its_source_agree(
    world: World, admin_user: Any, by_person: bool
) -> None:
    mapping = _seed(world)
    _hand_edit(world, admin_user, notes="12000", code="s1")
    people = [{"key": "s1", "name": "Tovin Hall", "notes": "12500"}]
    other = _teammate(world, "slow")
    world.session.add(
        RelationshipTypeDefinition(
            tenant_id=world.project.tenant_id,
            project_id=world.project.id,
            name="knows",
            display_name="Knows",
            from_entity_type="site",
            to_entity_type="site",
            cardinality=CARDINALITY_MANY_TO_MANY,
        )
    )
    run = create_operation_run(
        world.session,
        operation_type=_operation(world, admin_user, _upsert()),
        target_entity=other,
        parameters={"people": people},
        actor_id=admin_user.id,
        caller_capabilities=PROPOSE,
        by_person=by_person,
    )
    execute_operation_run(
        world.session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=PROPOSE,
        by_person=by_person,
    )
    world.session.commit()

    expected = "12500" if by_person else "12000"
    [related] = run.result["graph_effects"]["applied"][0]["entities"]
    assert related["reused"] is True
    assert ("notes" in related["properties"]) is by_person
    assert _notes(world) == (expected, expected)
    if by_person:
        # Another record's old value is not copied onto this run's result.
        assert "previous_value" not in run.result["replaced_hand_edits"][0]
    _sync(world, mapping)
    assert _notes(world) == (expected, expected)


def test_values_computed_during_the_run_are_an_automations_until_reviewed() -> None:
    run = OntologyOperationRun(policy_decision={}, result={COMPUTED_PARAMETERS_KEY: ["score"]})
    bindings = {
        "score": {"value": {"parameter": "score"}, "valid_from": {"now": True}},
        "note": {"parameter": "note"},
        "status": {"value": "done"},
    }
    person = uuid.uuid4()
    assert person_decisions(run, bindings) == {}

    record_person_decision(run, person)
    decided = person_decisions(run, bindings)
    assert set(decided) == {"note", "status"}
    assert isinstance(decided["note"], PersonDecision)
    assert decided["note"].person_id == person
    assert person_decisions(run, bindings, refs=["param:score"]) == {}

    record_person_decision(run, person, reviewed_output=True)
    assert set(person_decisions(run, bindings)) == {"score", "note", "status"}
