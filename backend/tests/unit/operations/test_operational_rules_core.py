"""Rule evaluation: one object, one occurrence, one operation."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.operational_rules import (
    OperationalRule,
    OperationalRuleFiring,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.rules.authorship import validate_parameter_bindings
from backend.modules.ontology.rules.evaluate import evaluate_rule
from backend.modules.ontology.rules.occurrence import (
    event_key,
    schedule_key,
    state_dwell_key,
    state_entered_key,
)

pytestmark = pytest.mark.unit


def _seed(session: Session, project: Project, name: str = "Grace Church") -> Entity:
    if not session.exec(
        select(EntityTypeDefinition).where(EntityTypeDefinition.name == "church")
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
                        {"name": "review", "display_name": "Review"},
                    ],
                },
            )
        )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name=name,
        properties={"owner": "ops"},
    )
    session.add(entity)
    session.flush()
    return entity


def _rule(session: Session, project: Project, admin_user, **kwargs) -> OperationalRule:
    operation_type = create_operation_type(
        session,
        project=project,
        name=kwargs.pop("op_name", "advance_review"),
        display_name="Advance review",
        target_entity_type="church",
        approval_policy=kwargs.pop(
            "approval_policy", {"requires_approval": True, "required_role": "editor"}
        ),
        execution_adapter="noop",
        effect_schema=kwargs.pop("effect_schema", None),
        actor_id=admin_user.id,
    )
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=kwargs.pop("name", "advance on entry"),
        entity_type="church",
        trigger_kind=kwargs.pop("trigger_kind", "state_entered"),
        trigger_config=kwargs.pop("trigger_config", {"state": "drafting"}),
        operation_type_id=operation_type.id,
        parameter_bindings=kwargs.pop(
            "parameter_bindings", {"assignee": {"property": "owner"}}
        ),
        effect_kind=kwargs.pop("effect_kind", "propose_operation"),
        enabled=True,
        created_by=admin_user.id,
    )
    session.add(rule)
    session.flush()
    return rule


def test_a_rule_fires_once_per_occurrence(
    db_session: Session, project: Project, admin_user
) -> None:
    """Delivery is at-least-once; the occurrence key makes the effect once."""
    entity = _seed(db_session, project)
    rule = _rule(db_session, project, admin_user)
    entered_at = datetime.now(timezone.utc)
    key = state_entered_key(
        entity_id=entity.id, to_state="drafting", entered_at=entered_at
    )

    first = evaluate_rule(
        db_session, rule=rule, entity=entity, occurrence_key=key, actor_id=admin_user.id
    )
    db_session.flush()
    assert first.fired is True
    assert first.operation_run_id is not None
    # The binding resolved from the object's own property.
    assert first.planned_parameters == {"assignee": "ops"}
    firing_event = db_session.exec(
        select(DomainEvent).where(DomainEvent.verb == "ontology.rule.fired")
    ).one()
    assert firing_event.asset_id == entity.id
    assert firing_event.payload["firing_id"] == str(first.firing_id)
    assert firing_event.payload["operation_run_id"] == str(first.operation_run_id)

    # Redelivery of the same arrival.
    second = evaluate_rule(
        db_session, rule=rule, entity=entity, occurrence_key=key, actor_id=admin_user.id
    )
    db_session.flush()
    assert second.fired is False
    assert "already claimed" in second.reason

    firings = db_session.exec(
        select(OperationalRuleFiring).where(OperationalRuleFiring.rule_id == rule.id)
    ).all()
    assert len(firings) == 1


def test_the_claim_and_the_run_are_one_transaction(
    db_session: Session, project: Project, admin_user
) -> None:
    """A consumed occurrence must never exist without the work it claimed."""
    entity = _seed(db_session, project)
    rule = _rule(db_session, project, admin_user)
    key = event_key(domain_event_id=uuid.uuid4())

    result = evaluate_rule(
        db_session, rule=rule, entity=entity, occurrence_key=key, actor_id=admin_user.id
    )
    db_session.flush()
    firing = db_session.exec(
        select(OperationalRuleFiring).where(OperationalRuleFiring.occurrence_key == key)
    ).one()
    assert firing.operation_run_id == result.operation_run_id
    assert firing.status == "succeeded"


def test_a_refused_proposal_still_consumes_its_occurrence(
    db_session: Session, project: Project, admin_user
) -> None:
    """Otherwise the same rejected proposal re-fires on every sweep forever."""
    entity = _seed(db_session, project)
    rule = _rule(db_session, project, admin_user)
    key = event_key(domain_event_id=uuid.uuid4())
    evaluate_rule(
        db_session, rule=rule, entity=entity, occurrence_key=key, actor_id=admin_user.id
    )
    db_session.flush()

    # A second, different occurrence against the same target: the open-run
    # guard refuses it.
    second_key = event_key(domain_event_id=uuid.uuid4())
    result = evaluate_rule(
        db_session,
        rule=rule,
        entity=entity,
        occurrence_key=second_key,
        actor_id=admin_user.id,
    )
    db_session.flush()
    assert result.fired is False
    firing = db_session.exec(
        select(OperationalRuleFiring).where(
            OperationalRuleFiring.occurrence_key == second_key
        )
    ).one()
    assert firing.status == "skipped"
    assert firing.error


def test_one_objects_pending_approval_does_not_block_another(
    db_session: Session, project: Project, admin_user
) -> None:
    """The whole reason this replaces the pipeline path.

    A managed pipeline proposes for N targets then parks the run until every
    one is decided, so approving 9 of 10 advances nothing. A rule-created run
    carries no pipeline run, so there is no gate to park at.
    """
    first = _seed(db_session, project, "First Church")
    second = _seed(db_session, project, "Second Church")
    rule = _rule(db_session, project, admin_user)

    a = evaluate_rule(
        db_session,
        rule=rule,
        entity=first,
        occurrence_key=event_key(domain_event_id=uuid.uuid4()),
        actor_id=admin_user.id,
    )
    b = evaluate_rule(
        db_session,
        rule=rule,
        entity=second,
        occurrence_key=event_key(domain_event_id=uuid.uuid4()),
        actor_id=admin_user.id,
    )
    db_session.flush()
    assert a.fired and b.fired
    assert a.operation_run_id != b.operation_run_id

    from backend.models.knowledge.ontology_operations import OntologyOperationRun

    runs = db_session.exec(
        select(OntologyOperationRun).where(
            OntologyOperationRun.id.in_([a.operation_run_id, b.operation_run_id])
        )
    ).all()
    assert {run.status for run in runs} == {"pending_approval"}
    # Neither is attached to a pipeline run, so neither can park one.
    assert all(run.managed_pipeline_run_id is None for run in runs)
    assert all(run.proposed_by_kind == "operational_rule" for run in runs)


def test_a_dry_run_writes_nothing(
    db_session: Session, project: Project, admin_user
) -> None:
    """Simulate is a planning path, not a rolled-back effect."""
    from backend.models.knowledge.ontology_operations import OntologyOperationRun

    entity = _seed(db_session, project)
    rule = _rule(db_session, project, admin_user)
    before_runs = len(db_session.exec(select(OntologyOperationRun)).all())

    result = evaluate_rule(
        db_session,
        rule=rule,
        entity=entity,
        occurrence_key=event_key(domain_event_id=uuid.uuid4()),
        actor_id=admin_user.id,
        dry_run=True,
    )
    db_session.flush()

    assert result.fired is False
    assert result.planned_parameters == {"assignee": "ops"}
    assert result.operation_run_id is None
    assert len(db_session.exec(select(OntologyOperationRun)).all()) == before_runs
    assert db_session.exec(select(OperationalRuleFiring)).all() == []


def test_occurrence_keys_distinguish_what_they_must() -> None:
    entity_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    later = now + timedelta(hours=1)

    # A second arrival in the same state is a new occurrence.
    assert state_entered_key(
        entity_id=entity_id, to_state="review", entered_at=now
    ) != state_entered_key(entity_id=entity_id, to_state="review", entered_at=later)

    # Editing the dwell threshold is a new ask.
    assert state_dwell_key(
        entity_id=entity_id, state="sent", entered_at=now, threshold_seconds=3600
    ) != state_dwell_key(
        entity_id=entity_id, state="sent", entered_at=now, threshold_seconds=7200
    )

    # A schedule keys on the bucket it meant to serve, per target.
    assert schedule_key(fire_bucket=now, entity_id=entity_id) != schedule_key(
        fire_bucket=later, entity_id=entity_id
    )
    assert schedule_key(fire_bucket=now, entity_id=entity_id) != schedule_key(
        fire_bucket=now, entity_id=None
    )

    # None of them is empty or None-ish, which is what the NOT NULL column and
    # the unique constraint depend on.
    for key in (
        state_entered_key(entity_id=entity_id, to_state="review", entered_at=now),
        state_dwell_key(
            entity_id=entity_id, state="sent", entered_at=now, threshold_seconds=60
        ),
        event_key(domain_event_id=uuid.uuid4()),
        schedule_key(fire_bucket=now, entity_id=None),
    ):
        assert key and isinstance(key, str)


_TRIAGED = {
    "version": 1,
    "effects": [
        {"kind": "update_target_properties", "properties": {"triage": {"value": "done"}}}
    ],
}


def test_an_executing_rule_runs_an_auto_approved_operation(
    db_session: Session, project: Project, admin_user
) -> None:
    """``execute_operation`` carries a policy-approved run through its effects."""
    from backend.models.knowledge.ontology_operations import OntologyOperationRun

    entity = _seed(db_session, project)
    rule = _rule(
        db_session,
        project,
        admin_user,
        effect_kind="execute_operation",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        effect_schema=_TRIAGED,
        parameter_bindings={},
    )
    result = evaluate_rule(
        db_session,
        rule=rule,
        entity=entity,
        occurrence_key=state_entered_key(
            entity_id=entity.id, to_state="drafting", entered_at=datetime.now(timezone.utc)
        ),
        actor_id=admin_user.id,
    )
    db_session.flush()

    run = db_session.get(OntologyOperationRun, result.operation_run_id)
    assert run is not None and run.status == "succeeded"
    db_session.refresh(entity)
    assert entity.properties["triage"] == "done"
    firing = db_session.get(OperationalRuleFiring, result.firing_id)
    assert firing is not None and firing.status == "succeeded"


def test_an_executing_rule_never_bypasses_required_approval(
    db_session: Session, project: Project, admin_user
) -> None:
    """The operation's approval policy outranks the rule's effect kind."""
    from backend.models.knowledge.ontology_operations import OntologyOperationRun

    entity = _seed(db_session, project)
    rule = _rule(
        db_session,
        project,
        admin_user,
        effect_kind="execute_operation",
        effect_schema=_TRIAGED,
        parameter_bindings={},
    )
    result = evaluate_rule(
        db_session,
        rule=rule,
        entity=entity,
        occurrence_key=state_entered_key(
            entity_id=entity.id, to_state="drafting", entered_at=datetime.now(timezone.utc)
        ),
        actor_id=admin_user.id,
    )
    db_session.flush()

    run = db_session.get(OntologyOperationRun, result.operation_run_id)
    assert run is not None and run.status == "pending_approval"
    db_session.refresh(entity)
    assert "triage" not in (entity.properties or {})


def _person(session, project, church, name, *, minute, relationship="led_by", **options):
    person = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        properties={"email": f"{name.lower()}@example.com"},
        **options,
    )
    session.add(person)
    session.flush()
    session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=church.id,
            to_entity_id=person.id,
            relationship_type=relationship,
            created_at=datetime(2026, 1, 1, 0, minute, tzinfo=timezone.utc),
        )
    )
    session.flush()
    return person


def test_inputs_can_come_from_the_object_and_whoever_was_linked_last(
    db_session: Session, project: Project, admin_user
) -> None:
    church = _seed(db_session, project)
    _person(db_session, project, church, "Ana", minute=1)
    ben = _person(db_session, project, church, "Ben", minute=2)
    _person(db_session, project, church, "Cal", minute=3, relationship="visited_by")
    _person(
        db_session, project, church, "Dee", minute=4, archived_at=datetime.now(timezone.utc)
    )
    link = {"relationship": "led_by"}
    rule = _rule(
        db_session,
        project,
        admin_user,
        parameter_bindings={
            "church_id": {"record": "id"},
            "church": {"record": "name"},
            "email": {"linked": {**link, "property": "email"}},
            "person_id": {"linked": {**link, "record": "id"}},
        },
    )

    def planned(entity):
        return evaluate_rule(
            db_session,
            rule=rule,
            entity=entity,
            occurrence_key="k",
            actor_id=admin_user.id,
            dry_run=True,
        )

    assert planned(church).planned_parameters == {
        "church_id": str(church.id),
        "church": "Grace Church",
        "email": "ben@example.com",
        "person_id": str(ben.id),
    }
    rule.parameter_bindings = {"church": {"linked": {**link, "direction": "in", "record": "name"}}}
    db_session.flush()
    assert planned(ben).planned_parameters == {"church": "Grace Church"}


def test_a_rule_does_not_fire_when_nobody_is_linked(
    db_session: Session, project: Project, admin_user
) -> None:
    church = _seed(db_session, project)
    rule = _rule(
        db_session,
        project,
        admin_user,
        parameter_bindings={
            "email": {"linked": {"relationship": "led_by", "property": "email"}}
        },
    )

    result = evaluate_rule(
        db_session, rule=rule, entity=church, occurrence_key="k", actor_id=admin_user.id
    )

    assert result.fired is False
    assert "nothing is linked by led_by" in result.reason
    assert db_session.exec(select(OperationalRuleFiring)).all() == []


@pytest.mark.parametrize(
    "binding",
    [
        {"record": "email"},
        {"linked": "led_by"},
        {"linked": {"relationship": "led_by"}},
        {"linked": {"relationship": "led_by", "property": "email", "record": "id"}},
        {"linked": {"relationship": "led_by", "property": "email", "direction": "up"}},
        {"linked": {"relationship": "", "property": "email"}},
        {"linked": {"relationship": "led_by", "property": "email"}, "literal": "x"},
    ],
)
def test_a_wrong_record_or_linked_input_is_refused(binding) -> None:
    with pytest.raises(ValueError, match="parameter binding 'to'"):
        validate_parameter_bindings({"to": binding})
