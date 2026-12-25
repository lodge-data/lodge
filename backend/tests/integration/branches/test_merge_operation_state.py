"""A merge keeps operation lifecycle facts and shows them on the survivor.

Merges are revision memberships: the merged-away entity keeps its operational
state and the runs that targeted it. These tests pin that the survivor reads
that state and history, that a restricted member's state stays off an open
survivor, that one real-world object is one idempotency target, and that a
merge never re-enters the initial state or re-fires initial-state rules.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.authz.capabilities import Capability
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.operational_rules import OperationalRule, OperationalRuleFiring
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.operations.errors import OpenOperationRunConflict
from backend.modules.ontology.operations.lifecycle_view import build_object_lifecycle
from backend.modules.ontology.operations.merged_object_state import (
    INHERITED_FROM_KEY,
    inherited_state_index,
)
from backend.modules.ontology.operations.object_state import (
    current_state_for_entity,
    ensure_object_state,
    record_state_transition,
)
from backend.modules.ontology.operations.run_lifecycle import create_operation_run
from backend.modules.ontology.operations.run_queries import list_operation_runs
from backend.modules.ontology.operations.runtime_view import build_operations_runtime
from backend.modules.ontology.rules.dispatch import (
    sweep_dwell_rules_for_project,
    sweep_scheduled_rules_for_project,
)
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.integration.branches.test_logical_merge_facts import _merge
from backend.tests.support.guest_access import define_dimension, restrict_entity

pytestmark = pytest.mark.integration


def _church(session: Session, project: Project, name: str) -> Entity:
    if not session.exec(
        select(EntityTypeDefinition).where(
            EntityTypeDefinition.project_id == project.id,
            EntityTypeDefinition.name == "church",
        )
    ).first():
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="church",
                display_name="Church",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "drafting",
                    "states": [
                        {"name": "drafting", "display_name": "Drafting"},
                        {"name": "sent", "display_name": "Sent"},
                        {"name": "replied", "display_name": "Replied"},
                    ],
                },
            )
        )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity


def _operation_type(
    session: Session, project: Project, name: str = "follow_up"
) -> OntologyOperationTypeDefinition:
    return create_operation_type(
        session,
        project=project,
        name=name,
        display_name=name,
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
    )


def _propose(
    session: Session, operation_type: OntologyOperationTypeDefinition, target: Entity
) -> OntologyOperationRun:
    return create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=target,
        caller_capabilities=frozenset({Capability.OPERATION_RUN_PROPOSE.value}),
    )


def _move(session: Session, entity: Entity, to_state: str) -> OntologyObjectState:
    row = ensure_object_state(session, entity)
    record_state_transition(session, object_state=row, entity=entity, to_state=to_state)
    session.flush()
    return row


def _runtime(session: Session, project: Project):
    return build_operations_runtime(
        session,
        project=project,
        entity_types=list(
            session.exec(
                select(EntityTypeDefinition).where(EntityTypeDefinition.project_id == project.id)
            ).all()
        ),
        entity_type="church",
    )


def _state_changed_events(session: Session, entity_id) -> int:
    return len(
        session.exec(
            select(DomainEvent).where(
                col(DomainEvent.verb) == "ontology.object.state_changed",
                col(DomainEvent.asset_id) == entity_id,
            )
        ).all()
    )


def test_survivor_inherits_a_merged_members_state_and_history(
    db_session: Session, project: Project
) -> None:
    survivor = _church(db_session, project, "Grace Survivor")
    member = _church(db_session, project, "Grace Member")
    member_row = _move(db_session, member, "sent")
    survivor_id, member_id = survivor.id, member.id
    entered_at = member_row.state_entered_at

    _merge(db_session, project, survivor, member)
    survivor = db_session.get(Entity, survivor_id)

    assert current_state_for_entity(db_session, survivor) == "sent"
    view = build_object_lifecycle(db_session, entity=survivor)
    assert view["now"]["state"] == "sent"
    assert [t["to_state"] for t in view["history"]["transitions"]] == ["sent", "drafting"]
    # Stored rows are never rewritten: the member keeps its own.
    assert (
        db_session.exec(
            select(OntologyObjectState).where(col(OntologyObjectState.entity_id) == member_id)
        )
        .one()
        .state
        == "sent"
    )
    # The runtime page reads the same state for the survivor.
    runtime = _runtime(db_session, project)
    shown = {item.id: item for item in runtime.objects}
    assert shown[survivor_id].state == "sent"
    assert member_id not in shown

    # The first write seeds the survivor's own row from the inherited state.
    events_before = _state_changed_events(db_session, survivor_id)
    transitions_before = len(db_session.exec(select(OntologyObjectStateTransition)).all())
    seeded = ensure_object_state(db_session, survivor)
    assert seeded.entity_id == survivor_id
    assert seeded.state == "sent"
    assert seeded.state_entered_at == entered_at
    assert seeded.previous_state == "drafting"
    assert seeded.state_context[INHERITED_FROM_KEY] == str(member_id)
    assert _state_changed_events(db_session, survivor_id) == events_before
    assert len(db_session.exec(select(OntologyObjectStateTransition)).all()) == transitions_before

    # ...so the history continues from the inherited state.
    record_state_transition(db_session, object_state=seeded, entity=survivor, to_state="replied")
    db_session.flush()
    latest = build_object_lifecycle(db_session, entity=survivor)
    assert latest["now"]["state"] == "replied"
    assert latest["history"]["transitions"][0]["from_state"] == "sent"


def test_most_recently_updated_member_state_wins(db_session: Session, project: Project) -> None:
    survivor = _church(db_session, project, "Hope Survivor")
    older = _church(db_session, project, "Hope Older")
    newer = _church(db_session, project, "Hope Newer")
    older_row = _move(db_session, older, "sent")
    newer_row = _move(db_session, newer, "replied")
    older_row.updated_at = datetime.now(timezone.utc) - timedelta(hours=1)
    newer_row.updated_at = datetime.now(timezone.utc)
    db_session.add_all([older_row, newer_row])
    db_session.flush()
    survivor_id = survivor.id

    _merge(db_session, project, survivor, older)
    _merge(db_session, project, db_session.get(Entity, survivor_id), newer)

    assert current_state_for_entity(db_session, db_session.get(Entity, survivor_id)) == "replied"


def test_survivors_own_state_wins_over_a_members(db_session: Session, project: Project) -> None:
    survivor = _church(db_session, project, "Faith Survivor")
    member = _church(db_session, project, "Faith Member")
    _move(db_session, survivor, "replied")
    _move(db_session, member, "sent")
    survivor_id = survivor.id

    _merge(db_session, project, survivor, member)
    survivor = db_session.get(Entity, survivor_id)

    assert current_state_for_entity(db_session, survivor) == "replied"
    assert build_object_lifecycle(db_session, entity=survivor)["now"]["state"] == "replied"
    assert (
        inherited_state_index(db_session, project_id=project.id, tenant_id=project.tenant_id) == {}
    )


def test_a_restricted_members_state_does_not_reach_an_open_survivor(
    db_session: Session, project: Project
) -> None:
    survivor = _church(db_session, project, "Joy Survivor")
    member = _church(db_session, project, "Joy Restricted")
    _move(db_session, member, "sent")
    keys = define_dimension(db_session, project, "merge_state_access", ["staff"])
    restrict_entity(db_session, keys, member.id, "staff")
    survivor_id = survivor.id

    _merge(db_session, project, survivor, member)
    survivor = db_session.get(Entity, survivor_id)

    # Not "sent": the survivor is still at its type's initial state.
    assert current_state_for_entity(db_session, survivor) == "drafting"
    assert build_object_lifecycle(db_session, entity=survivor)["now"] is None
    assert (
        inherited_state_index(db_session, project_id=project.id, tenant_id=project.tenant_id) == {}
    )
    assert ensure_object_state(db_session, survivor).state_context == {}


def test_runs_on_a_merged_member_appear_in_the_survivors_history(
    db_session: Session, project: Project, member
) -> None:
    survivor = _church(db_session, project, "Mercy Survivor")
    merged = _church(db_session, project, "Mercy Member")
    operation_type = _operation_type(db_session, project)
    run = _propose(db_session, operation_type, merged)
    db_session.flush()
    survivor_id, member_id, run_id = survivor.id, merged.id, run.id

    _merge(db_session, project, survivor, merged)
    survivor = db_session.get(Entity, survivor_id)

    view = build_object_lifecycle(db_session, entity=survivor)
    assert [item["id"] for item in view["pending"]] == [str(run_id)]
    assert {event["operation_run_id"] for event in view["operation_history"]["events"]} == {
        str(run_id)
    }
    listed = list_operation_runs(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        target_entity_id=survivor_id,
    )
    assert [item.id for item in listed] == [run_id]
    # The stored run still names the entity it was created against.
    assert db_session.get(OntologyOperationRun, run_id).target_entity_id == member_id

    with _as(project, member):
        runtime = _runtime(db_session, project)
    shown = {item.id: item for item in runtime.objects}
    assert shown[survivor_id].open_operation_count == 1
    assert shown[survivor_id].pending_approval_count == 1
    assert shown[survivor_id].latest_operation.id == run_id
    assert runtime.object_types[0].open_operation_count == 1


def test_idempotency_treats_a_members_open_run_as_the_same_target(
    db_session: Session, project: Project
) -> None:
    survivor = _church(db_session, project, "Peace Survivor")
    member = _church(db_session, project, "Peace Member")
    operation_type = _operation_type(db_session, project)
    first = _propose(db_session, operation_type, member)
    db_session.flush()
    survivor_id = survivor.id

    _merge(db_session, project, survivor, member)
    survivor = db_session.get(Entity, survivor_id)

    with pytest.raises(OpenOperationRunConflict) as conflict:
        _propose(db_session, operation_type, survivor)
    assert conflict.value.run_id == first.id


def test_a_merge_does_not_enter_the_initial_state_or_refire_its_rules(
    db_session: Session, project: Project, admin_user
) -> None:
    survivor = _church(db_session, project, "Trust Survivor")
    member = _church(db_session, project, "Trust Member")
    waiting = _church(db_session, project, "Trust Waiting")
    _move(db_session, member, "sent")
    operation_type = _operation_type(db_session, project, "triage_new")
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="triage_new",
        entity_type="church",
        trigger_kind="schedule",
        trigger_config={"schedule": "*/15 * * * *", "state": "drafting"},
        operation_type_id=operation_type.id,
        enabled=True,
        created_by=admin_user.id,
    )
    db_session.add(rule)
    survivor_id, waiting_id = survivor.id, waiting.id

    _merge(db_session, project, survivor, member)
    now = datetime.now(timezone.utc)
    rule.next_fire_at = now - timedelta(minutes=1)
    db_session.add(rule)
    db_session.flush()

    result = sweep_scheduled_rules_for_project(db_session, project_id=project.id, now=now)
    db_session.flush()

    # Only the never-moved church is "waiting in the initial state"; the
    # survivor is in the state it inherited, so the rule leaves it alone.
    assert result["fired"] == 1
    firing = db_session.exec(select(OperationalRuleFiring)).one()
    assert firing.entity_id == waiting_id
    assert survivor_id != waiting_id


def test_dwell_follows_the_survivor_without_refiring_for_the_member(
    db_session: Session, project: Project, admin_user
) -> None:
    survivor = _church(db_session, project, "Charity Survivor")
    member = _church(db_session, project, "Charity Member")
    row = _move(db_session, member, "sent")
    row.state_entered_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db_session.add(row)
    operation_type = _operation_type(db_session, project, "chase")
    db_session.add(
        OperationalRule(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="chase",
            entity_type="church",
            trigger_kind="state_dwell",
            trigger_config={"state": "sent", "threshold_seconds": 3600},
            operation_type_id=operation_type.id,
            enabled=True,
            created_by=admin_user.id,
        )
    )
    db_session.flush()
    survivor_id = survivor.id

    # The member's arrival fires once before the merge.
    assert sweep_dwell_rules_for_project(db_session, project_id=project.id)["fired"] == 1
    db_session.flush()

    _merge(db_session, project, survivor, member)

    # The survivor holds the same arrival; it is the same occurrence, not a new one.
    after = sweep_dwell_rules_for_project(db_session, project_id=project.id)
    db_session.flush()
    assert after["fired"] == 0
    assert after["skipped"] == 1
    firings = db_session.exec(select(OperationalRuleFiring)).all()
    assert [item.entity_id for item in firings] == [member.id]
    assert survivor_id not in {item.entity_id for item in firings}
