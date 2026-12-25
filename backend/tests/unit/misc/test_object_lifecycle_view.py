"""One object's lifecycle, assembled from four places that never met before."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyOperationEvent,
    OntologyOperationRun,
)
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.operations.lifecycle_view import build_object_lifecycle
from backend.modules.ontology.operations.object_state import (
    ensure_object_state,
    record_state_transition,
)

pytestmark = pytest.mark.unit

STATES = ["drafting", "awaiting_approval", "sent", "replied"]


def _seed(session: Session, project: Project, name: str = "Acme Corp") -> Entity:
    if not session.exec(
        select(EntityTypeDefinition).where(EntityTypeDefinition.name == "prospect")
    ).first():
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="prospect",
                display_name="Prospect",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "drafting",
                    "states": [
                        {"name": s, "display_name": s.replace("_", " ").title()}
                        for s in STATES
                    ],
                },
            )
        )
        session.flush()
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="prospect",
        canonical_name=name,
        properties={},
    )
    session.add(entity)
    session.flush()
    return entity


def _operation_type(session: Session, project: Project, name: str = "send_outreach"):
    return create_operation_type(
        session,
        project=project,
        name=name,
        display_name=name,
        target_entity_type="prospect",
        execution_adapter="noop",
    )


def _rule(
    session: Session,
    project: Project,
    *,
    name: str,
    trigger_kind: str,
    trigger_config: dict,
    enabled: bool = True,
) -> OperationalRule:
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        entity_type="prospect",
        trigger_kind=trigger_kind,
        trigger_config=trigger_config,
        condition={},
        effect_kind="propose_operation",
        operation_type_id=_operation_type(
            session, project, name="op_" + name.replace(" ", "_")
        ).id,
        parameter_bindings={},
        enabled=enabled,
    )
    session.add(rule)
    session.flush()
    return rule


def test_an_entity_with_no_state_row_reports_no_state(
    db_session: Session, project: Project
) -> None:
    """Not every entity is in a lifecycle, and that must not read as an error."""
    entity = _seed(db_session, project)

    view = build_object_lifecycle(db_session, entity=entity)

    assert view["now"] is None
    assert view["history"]["transitions"] == []


def test_the_view_reports_the_current_state_and_how_long_it_has_sat_there(
    db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    state = ensure_object_state(db_session, entity)
    state.state_entered_at = (utcnow() - timedelta(hours=6)).replace(tzinfo=None)
    db_session.add(state)
    db_session.flush()

    view = build_object_lifecycle(db_session, entity=entity)

    assert view["now"]["state"] == "drafting"
    # Six hours, allowing for the seconds the test itself takes.
    assert 21000 < view["now"]["dwell_seconds"] < 22200


def test_a_disabled_rule_still_appears_and_says_why_it_is_not_watching(
    db_session: Session, project: Project
) -> None:
    """The headline case.

    "A rule exists but is switched off" is the most common answer to "why did
    nothing happen". A view that hid disabled rules would send a reader
    hunting for a rule that was in front of them the whole time.
    """
    entity = _seed(db_session, project)
    ensure_object_state(db_session, entity)
    _rule(
        db_session,
        project,
        name="draft outreach",
        trigger_kind="state_dwell",
        trigger_config={"state": "drafting", "threshold_seconds": 3600},
        enabled=False,
    )

    view = build_object_lifecycle(db_session, entity=entity)

    assert len(view["next"]) == 1
    watch = view["next"][0]
    assert watch["enabled"] is False
    assert watch["watching_now"] is False
    assert watch["reason"] == "rule is disabled"


def test_a_dwell_rule_for_the_current_state_reports_when_it_will_fire(
    db_session: Session, project: Project
) -> None:
    """The deadline an operator otherwise has to compute by hand."""
    entity = _seed(db_session, project)
    state = ensure_object_state(db_session, entity)
    entered = utcnow() - timedelta(days=1)
    state.state_entered_at = entered.replace(tzinfo=None)
    db_session.add(state)
    db_session.flush()
    _rule(
        db_session,
        project,
        name="follow up",
        trigger_kind="state_dwell",
        trigger_config={"state": "drafting", "threshold_seconds": 3 * 86400},
    )

    watch = build_object_lifecycle(db_session, entity=entity)["next"][0]

    assert watch["watching_now"] is True
    assert watch["fires_at"] is not None
    # Entered a day ago with a three-day threshold, so two days out.
    assert watch["fires_at"].startswith((entered + timedelta(days=3)).strftime("%Y-%m-%d"))
    assert "3 days" in watch["reason"]


def test_a_dwell_rule_for_a_different_state_is_not_watching_this_object(
    db_session: Session, project: Project
) -> None:
    """Parked is a real answer, and the view has to be able to give it."""
    entity = _seed(db_session, project)
    ensure_object_state(db_session, entity)
    _rule(
        db_session,
        project,
        name="chase reply",
        trigger_kind="state_dwell",
        trigger_config={"state": "sent", "threshold_seconds": 3600},
    )

    watch = build_object_lifecycle(db_session, entity=entity)["next"][0]

    assert watch["watching_now"] is False
    assert watch["reason"] == "waits for sent; currently drafting"


def test_a_rule_for_another_entity_type_does_not_appear(
    db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    ensure_object_state(db_session, entity)
    rule = _rule(
        db_session,
        project,
        name="unrelated",
        trigger_kind="state_entered",
        trigger_config={"state": "drafting"},
    )
    rule.entity_type = "invoice"
    db_session.add(rule)
    db_session.flush()

    assert build_object_lifecycle(db_session, entity=entity)["next"] == []


def test_history_is_the_durable_record_newest_first(
    db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    state = ensure_object_state(db_session, entity)
    for to_state in ("awaiting_approval", "sent"):
        record_state_transition(
            db_session, object_state=state, entity=entity, to_state=to_state
        )
    db_session.flush()

    history = build_object_lifecycle(db_session, entity=entity)["history"]

    assert [t["to_state"] for t in history["transitions"]] == [
        "sent",
        "awaiting_approval",
        "drafting",
    ]
    # The initial entry has no origin, which is what marks it as the ignition.
    assert history["transitions"][-1]["from_state"] is None
    assert history["transitions"][-1]["from_state_display_name"] is None
    assert history["has_more"] is False
    # Each step reads with the labels the state badge shows, not the raw keys.
    assert [
        (t["from_state_display_name"], t["to_state_display_name"])
        for t in history["transitions"]
    ] == [("Awaiting Approval", "Sent"), ("Drafting", "Awaiting Approval"), (None, "Drafting")]


def test_history_reports_when_it_is_truncated(
    db_session: Session, project: Project
) -> None:
    """A truncated history that looks complete is worse than no history."""
    entity = _seed(db_session, project)
    state = ensure_object_state(db_session, entity)
    for index in range(5):
        record_state_transition(
            db_session,
            object_state=state,
            entity=entity,
            to_state=STATES[index % len(STATES)],
        )
    db_session.flush()

    history = build_object_lifecycle(db_session, entity=entity, history_limit=3)[
        "history"
    ]

    assert len(history["transitions"]) == 3
    assert history["has_more"] is True


def test_only_unconcluded_runs_are_reported_as_pending(
    db_session: Session, project: Project
) -> None:
    """Pending means someone still has to act, not "has ever run"."""
    entity = _seed(db_session, project)
    ensure_object_state(db_session, entity)
    operation_type = _operation_type(db_session, project)
    for status in ("pending_approval", "succeeded", "failed"):
        db_session.add(
            OntologyOperationRun(
                tenant_id=project.tenant_id,
                project_id=project.id,
                operation_type_id=operation_type.id,
                target_entity_id=entity.id,
                status=status,
                parameters={},
                proposed_by_kind="user",
            )
        )
    db_session.flush()

    pending = build_object_lifecycle(db_session, entity=entity)["pending"]

    assert [run["status"] for run in pending] == ["pending_approval"]
    assert pending[0]["operation_display_name"] == operation_type.display_name


def test_operation_history_returns_entity_audit_events_newest_first(
    db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    other = _seed(db_session, project, name="Other")
    operation_type = _operation_type(db_session, project)
    run = OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_type_id=operation_type.id,
        target_entity_id=entity.id,
        status="succeeded",
        parameters={},
        proposed_by_kind="user",
    )
    other_run = OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_type_id=operation_type.id,
        target_entity_id=other.id,
        status="failed",
        parameters={},
        proposed_by_kind="user",
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="other-operation-history",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(branch)
    db_session.flush()
    branch_run = OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_type_id=operation_type.id,
        target_entity_id=entity.id,
        status="failed",
        parameters={},
        proposed_by_kind="user",
        project_branch_id=branch.id,
    )
    db_session.info["explicit_branch_target"] = branch_run.project_branch_id
    db_session.add_all([run, other_run, branch_run])
    db_session.flush()
    db_session.add_all([
        OntologyOperationEvent(
            tenant_id=project.tenant_id,
            project_id=project.id,
            operation_run_id=run.id,
            kind="created",
            payload={},
        ),
        OntologyOperationEvent(
            tenant_id=project.tenant_id,
            project_id=project.id,
            operation_run_id=run.id,
            kind="succeeded",
            payload={"detail": "Delivered"},
        ),
        OntologyOperationEvent(
            tenant_id=project.tenant_id,
            project_id=project.id,
            operation_run_id=other_run.id,
            kind="failed",
            payload={"error": "Not ours"},
        ),
        OntologyOperationEvent(
            tenant_id=project.tenant_id,
            project_id=project.id,
            operation_run_id=branch_run.id,
            kind="failed",
            payload={"error": "Sibling branch"},
            project_branch_id=branch_run.project_branch_id,
        ),
    ])
    db_session.flush()
    db_session.info.pop("explicit_branch_target")

    history = build_object_lifecycle(db_session, entity=entity)["operation_history"]

    assert [event["kind"] for event in history["events"]] == ["succeeded", "created"]
    assert history["events"][0]["operation_display_name"] == operation_type.display_name
    assert history["events"][0]["payload"] == {"detail": "Delivered"}
    assert history["has_more"] is False


def test_another_objects_state_does_not_leak_into_this_one(
    db_session: Session, project: Project
) -> None:
    first = _seed(db_session, project, name="First")
    second = _seed(db_session, project, name="Second")
    ensure_object_state(db_session, first)
    state = ensure_object_state(db_session, second)
    record_state_transition(
        db_session, object_state=state, entity=second, to_state="sent"
    )
    db_session.flush()

    view = build_object_lifecycle(db_session, entity=first)

    assert view["now"]["state"] == "drafting"
    assert [t["to_state"] for t in view["history"]["transitions"]] == ["drafting"]


def test_the_view_never_writes(db_session: Session, project: Project) -> None:
    """A read path that fires a rule would be a trap.

    This assembles the same data the engine reads, so it has to be provably
    inert: no state row created, no transition recorded, no run proposed.
    """
    entity = _seed(db_session, project)
    ensure_object_state(db_session, entity)
    _rule(
        db_session,
        project,
        name="fire me",
        trigger_kind="state_dwell",
        trigger_config={"state": "drafting", "threshold_seconds": 1},
    )
    db_session.flush()

    def counts() -> tuple[int, int]:
        return (
            len(db_session.exec(select(OntologyOperationRun)).all()),
            len(db_session.exec(select(OntologyObjectState)).all()),
        )

    before = counts()
    build_object_lifecycle(db_session, entity=entity)
    db_session.flush()

    assert counts() == before


def test_an_overdue_dwell_rule_says_it_is_due(
    db_session: Session, project: Project
) -> None:
    """Past the threshold but not yet swept is a distinct, visible state."""
    entity = _seed(db_session, project)
    state = ensure_object_state(db_session, entity)
    state.state_entered_at = (utcnow() - timedelta(days=10)).replace(tzinfo=None)
    db_session.add(state)
    db_session.flush()
    _rule(
        db_session,
        project,
        name="overdue",
        trigger_kind="state_dwell",
        trigger_config={"state": "drafting", "threshold_seconds": 86400},
    )

    watch = build_object_lifecycle(db_session, entity=entity)["next"][0]

    assert watch["watching_now"] is True
    assert watch["reason"] == "threshold passed; due on the next sweep"


def test_the_state_is_returned_with_the_label_the_rest_of_the_product_uses(
    db_session: Session, project: Project
) -> None:
    """The key is storage; the badge beside this one shows the display name.

    Returning only the key made the same object read "awaiting_approval" here
    and "Awaiting Approval" in the status pill six inches away.
    """
    entity = _seed(db_session, project)
    state = ensure_object_state(db_session, entity)
    record_state_transition(
        db_session, object_state=state, entity=entity, to_state="awaiting_approval"
    )
    db_session.flush()

    now = build_object_lifecycle(db_session, entity=entity)["now"]

    assert now["state"] == "awaiting_approval"
    assert now["state_display_name"] == "Awaiting Approval"
    assert now["previous_state"] == "drafting"
    assert now["previous_state_display_name"] == "Drafting"


def test_an_unknown_state_falls_back_to_its_key(
    db_session: Session, project: Project
) -> None:
    """A state the type no longer declares must still render as something."""
    entity = _seed(db_session, project)
    state = ensure_object_state(db_session, entity)
    state.state = "retired_state_no_longer_declared"
    db_session.add(state)
    db_session.flush()

    now = build_object_lifecycle(db_session, entity=entity)["now"]

    assert now["state_display_name"] == "retired_state_no_longer_declared"
