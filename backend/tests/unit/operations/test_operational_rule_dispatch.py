"""Dispatch: a durable watermark, dwell, and the schedule cold start."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.models.events.operational_map_events import OperationalMapEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.operational_rules import (
    OperationalRule,
    OperationalRuleDispatchCursor,
    OperationalRuleFiring,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.operations.object_state import ensure_object_state
from backend.modules.ontology.rules.dispatch import (
    dispatch_events_for_project,
    sweep_dwell_rules_for_project,
    sweep_scheduled_rules_for_project,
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
                        {"name": "sent", "display_name": "Sent"},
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


def _rule(session, project, admin_user, *, trigger_kind, trigger_config, op_name):
    operation_type = create_operation_type(
        session,
        project=project,
        name=op_name,
        display_name=op_name,
        target_entity_type="church",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    rule = OperationalRule(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=op_name,
        entity_type="church",
        trigger_kind=trigger_kind,
        trigger_config=trigger_config,
        operation_type_id=operation_type.id,
        enabled=True,
        created_by=admin_user.id,
    )
    session.add(rule)
    session.flush()
    return rule


def _state_event(session, project, entity, to_state: str, *, emitted_at=None) -> DomainEvent:
    from backend.modules.events.bus import build_domain_event, publish_and_persist

    event = publish_and_persist(
        session,
        build_domain_event(
            verb="ontology.object.state_changed",
            asset_kind="entity",
            asset_id=entity.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            payload={"to_state": to_state, "from_state": None},
        ),
    )
    if emitted_at is not None:
        event.emitted_at = emitted_at
        session.add(event)
        session.flush()
    return event


def test_a_replayed_window_does_not_refire(
    db_session: Session, project: Project, admin_user
) -> None:
    """A re-served page is safe because the occurrence keys on the event id.

    A crash between firing and committing the watermark re-serves the page,
    as does the migration's bounded re-sweep. A sweep that re-reads an event
    it already served must not propose twice.
    """
    entity = _seed(db_session, project)
    _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="state_entered",
        trigger_config={"state": "drafting"},
        op_name="on_drafting",
    )
    _state_event(db_session, project, entity, "drafting")
    db_session.flush()

    first = dispatch_events_for_project(db_session, project_id=project.id)
    db_session.flush()
    assert first["fired"] == 1

    # Rewind the watermark: the same events are served again.
    cursor = db_session.exec(select(OperationalRuleDispatchCursor)).one()
    cursor.last_sequence = 0
    db_session.add(cursor)
    db_session.flush()

    second = dispatch_events_for_project(db_session, project_id=project.id)
    db_session.flush()
    assert second["fired"] == 0

    # Exactly one proposal exists. Creating that operation run put the object
    # into its initial state, which is itself a state_changed event, so the
    # replay sees a second distinct occurrence -- it is correctly refused by
    # the open-run guard and recorded as skipped rather than proposing twice.
    firings = db_session.exec(select(OperationalRuleFiring)).all()
    assert [f.status for f in firings].count("succeeded") == 1
    assert all(f.status in {"succeeded", "skipped"} for f in firings)
    assert len({f.operation_run_id for f in firings if f.operation_run_id}) == 1


def test_the_watermark_advances_so_a_backlog_is_not_rescanned_forever(
    db_session: Session, project: Project, admin_user
) -> None:
    entity = _seed(db_session, project)
    _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="state_entered",
        trigger_config={"state": "drafting"},
        op_name="advance",
    )
    event = _state_event(db_session, project, entity, "drafting")
    db_session.flush()

    first = dispatch_events_for_project(db_session, project_id=project.id)
    db_session.flush()
    cursor = db_session.exec(select(OperationalRuleDispatchCursor)).one()
    assert first["events"] == 1
    assert cursor.last_sequence >= _sequence_of(db_session, event)
    # The proposal's own events are ahead of the watermark; the served one is not.
    assert dispatch_events_for_project(db_session, project_id=project.id)["fired"] == 0


def _sequence_of(session: Session, event: DomainEvent) -> int:
    return session.exec(
        select(OperationalMapEvent.sequence).where(OperationalMapEvent.domain_event_id == event.id)
    ).one()


def _proposals(session: Session) -> list[OperationalRuleFiring]:
    return list(
        session.exec(
            select(OperationalRuleFiring).where(OperationalRuleFiring.status == "succeeded")
        ).all()
    )


def test_every_rule_waking_verb_is_written_to_the_outbox() -> None:
    """The dispatcher reads the outbox; a verb it does not carry would never fire."""
    from backend.modules.ontology.rules.dispatch import _VERB_TRIGGERS
    from backend.modules.realtime.operational_map_outbox import TOPICS_BY_VERB

    assert set(_VERB_TRIGGERS) <= set(TOPICS_BY_VERB)


def test_an_event_committed_behind_the_clock_watermark_still_fires_once(
    db_session: Session, project: Project, admin_user
) -> None:
    """A long transaction commits an event stamped long before the last sweep.

    Materialization stamps its state events before it writes them and can run
    for minutes. A sweep that committed in between advanced the ``emitted_at``
    watermark past that stamp, so the event, once committed, sat behind the
    watermark minus its 30s overlap forever. Its outbox sequence is allocated
    under the stream lock at commit, so it is still ahead of the watermark.
    """
    entity = _seed(db_session, project)
    _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="state_entered",
        trigger_config={"state": "sent"},
        op_name="on_sent",
    )
    # A sweep has already run; its watermark is past everything so far.
    dispatch_events_for_project(db_session, project_id=project.id)
    db_session.flush()

    # The long transaction's event lands now, stamped an hour ago -- far
    # behind the old watermark minus its overlap.
    late = _state_event(
        db_session,
        project,
        entity,
        "sent",
        emitted_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    db_session.flush()

    first = dispatch_events_for_project(db_session, project_id=project.id)
    db_session.flush()
    again = dispatch_events_for_project(db_session, project_id=project.id)
    db_session.flush()

    assert first["fired"] == 1
    assert again["fired"] == 0
    [firing] = _proposals(db_session)
    assert firing.entity_id == entity.id
    assert str(late.id) in firing.occurrence_key


def test_a_bulk_chunk_sharing_one_instant_does_not_freeze_the_cursor(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """More events than fit on one page can share one ``emitted_at``.

    Ordered by (emitted_at, id) and advanced to the last row's stamp, every
    sweep would re-read the same page, and nothing after that chunk would be
    dispatched. The sequence is unique per row, so each page steps strictly forward.
    """
    from backend.modules.ontology.rules import dispatch as dispatch_module

    monkeypatch.setattr(dispatch_module, "_MAX_EVENTS_PER_SWEEP", 2)
    chunk = [_seed(db_session, project, name=f"Church {index}") for index in range(3)]
    _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="state_entered",
        trigger_config={"state": "sent"},
        op_name="bulk_sent",
    )
    dispatch_events_for_project(db_session, project_id=project.id)
    one_instant = datetime.now(timezone.utc)
    for entity in chunk:
        _state_event(db_session, project, entity, "sent", emitted_at=one_instant)
    later = _seed(db_session, project, name="Later Church")
    _state_event(db_session, project, later, "sent")
    db_session.flush()

    for _ in range(4):
        dispatch_events_for_project(db_session, project_id=project.id)
        db_session.flush()

    fired_for = [firing.entity_id for firing in _proposals(db_session)]
    assert sorted(fired_for) == sorted([*(entity.id for entity in chunk), later.id])


def test_a_backlog_of_other_verbs_is_crossed_in_bounded_steps(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    from backend.modules.events.bus import build_domain_event, publish_and_persist
    from backend.modules.ontology.rules import dispatch as dispatch_module

    monkeypatch.setattr(dispatch_module, "_MAX_ROWS_SCANNED_PER_SWEEP", 2)
    entity = _seed(db_session, project)
    _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="state_entered",
        trigger_config={"state": "sent"},
        op_name="after_backlog",
    )
    dispatch_events_for_project(db_session, project_id=project.id)
    for _ in range(3):
        publish_and_persist(
            db_session,
            build_domain_event(
                verb="asset.created",
                asset_kind="entity",
                asset_id=entity.id,
                project_id=project.id,
                tenant_id=project.tenant_id,
            ),
        )
    _state_event(db_session, project, entity, "sent")
    db_session.flush()

    first = dispatch_events_for_project(db_session, project_id=project.id)
    second = dispatch_events_for_project(db_session, project_id=project.id)
    db_session.flush()

    assert (first["fired"], second["fired"]) == (0, 1)


def test_a_project_without_event_rules_steps_over_its_stream(
    db_session: Session, project: Project
) -> None:
    entity = _seed(db_session, project)
    dispatch_events_for_project(db_session, project_id=project.id)
    event = _state_event(db_session, project, entity, "sent")
    db_session.flush()

    result = dispatch_events_for_project(db_session, project_id=project.id)

    assert result["events"] == 0
    cursor = db_session.exec(select(OperationalRuleDispatchCursor)).one()
    assert cursor.last_sequence == _sequence_of(db_session, event)


def test_a_rule_only_wakes_for_the_state_it_watches(
    db_session: Session, project: Project, admin_user
) -> None:
    entity = _seed(db_session, project)
    _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="state_entered",
        trigger_config={"state": "sent"},
        op_name="on_sent",
    )
    _state_event(db_session, project, entity, "drafting")
    db_session.flush()

    result = dispatch_events_for_project(db_session, project_id=project.id)
    db_session.flush()
    assert result["fired"] == 0


def test_dwell_fires_only_past_the_threshold(
    db_session: Session, project: Project, admin_user
) -> None:
    """ "No reply after three days", without a cron re-deriving the world."""
    entity = _seed(db_session, project)
    state = ensure_object_state(db_session, entity)
    db_session.flush()
    _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="state_dwell",
        trigger_config={"state": "drafting", "threshold_seconds": 3600},
        op_name="follow_up",
    )

    # Just arrived: nothing is due.
    assert sweep_dwell_rules_for_project(db_session, project_id=project.id)["fired"] == 0

    state.state_entered_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db_session.add(state)
    db_session.flush()

    fired = sweep_dwell_rules_for_project(db_session, project_id=project.id)
    db_session.flush()
    assert fired["fired"] == 1

    # A second sweep at the same threshold is the same occurrence.
    again = sweep_dwell_rules_for_project(db_session, project_id=project.id)
    db_session.flush()
    assert again["fired"] == 0


def test_a_schedule_skips_missed_buckets_rather_than_replaying_them(
    db_session: Session, project: Project, admin_user
) -> None:
    """Replaying stale operational actions is worse than skipping them.

    The count is reported rather than dropped, so a stalled scheduler is
    visible instead of silently swallowed.
    """
    _seed(db_session, project)
    rule = _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="schedule",
        trigger_config={"schedule": "0 * * * *"},
        op_name="hourly_sweep",
    )
    # Due six hours ago, and nothing ran in between.
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    rule.next_fire_at = now - timedelta(hours=6)
    db_session.add(rule)
    db_session.flush()

    result = sweep_scheduled_rules_for_project(db_session, project_id=project.id, now=now)
    db_session.flush()

    assert result["missed_buckets"] >= 5
    assert result["fired"] == 1
    # The cursor advanced past the backlog rather than re-serving it.
    assert rule.next_fire_at > now
    assert rule.last_fired_bucket <= now


def test_a_schedule_is_the_cold_start_with_no_inbound_data(
    db_session: Session, project: Project, admin_user
) -> None:
    """Nothing landed and nobody clicked; the rule still starts the work."""
    entity = _seed(db_session, project)
    rule = _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="schedule",
        trigger_config={"schedule": "0 8 * * *"},
        op_name="daily_prospecting",
    )
    now = datetime.now(timezone.utc)
    rule.next_fire_at = now - timedelta(minutes=1)
    db_session.add(rule)
    db_session.flush()

    result = sweep_scheduled_rules_for_project(db_session, project_id=project.id, now=now)
    db_session.flush()
    assert result["fired"] == 1

    firing = db_session.exec(select(OperationalRuleFiring)).one()
    assert firing.entity_id == entity.id
    assert firing.operation_run_id is not None
    assert firing.occurrence_key.startswith("sched:")


def test_a_schedule_in_the_initial_state_reaches_objects_never_transitioned(
    db_session: Session, project: Project, admin_user
) -> None:
    """A materialized object has no state row until it moves; it is still waiting.

    Filtering on stored rows alone made every such object invisible to an
    initial-state schedule, so the work it existed to start never started.
    """
    waiting = _seed(db_session, project, name="Waiting Church")
    moved = _seed(db_session, project, name="Moved Church")
    state = ensure_object_state(db_session, moved)
    state.state = "sent"
    db_session.add(state)
    rule = _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="schedule",
        trigger_config={"schedule": "*/15 * * * *", "state": "drafting"},
        op_name="triage_new",
    )
    now = datetime.now(timezone.utc)
    rule.next_fire_at = now - timedelta(minutes=1)
    db_session.add(rule)
    db_session.flush()

    result = sweep_scheduled_rules_for_project(db_session, project_id=project.id, now=now)
    db_session.flush()

    assert result["fired"] == 1
    firing = db_session.exec(select(OperationalRuleFiring)).one()
    assert firing.entity_id == waiting.id


def test_a_schedule_in_a_later_state_ignores_objects_never_transitioned(
    db_session: Session, project: Project, admin_user
) -> None:
    """Only the initial state is implied by a missing row."""
    _seed(db_session, project)
    rule = _rule(
        db_session,
        project,
        admin_user,
        trigger_kind="schedule",
        trigger_config={"schedule": "*/15 * * * *", "state": "sent"},
        op_name="follow_up",
    )
    now = datetime.now(timezone.utc)
    rule.next_fire_at = now - timedelta(minutes=1)
    db_session.add(rule)
    db_session.flush()

    result = sweep_scheduled_rules_for_project(db_session, project_id=project.id, now=now)
    assert result["fired"] == 0
