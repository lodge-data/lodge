"""Waking rules: a durable event cursor, and a sweep for time-based triggers.

The existing sensor engine reads a time lookback with no cursor. That is not a
delivery guarantee -- a worker down longer than the window drops events
silently, and nothing notices. This reads strictly forward from a durable
watermark, and correctness of a re-read comes from the occurrence key.

The watermark is the project's Main stream in ``operational_map_events``, the
outbox every rule-waking event is written to in its business transaction. Its
``sequence`` is allocated at commit under a per-stream advisory lock, so
the committed rows of a stream are always a prefix of it: once the tail is
visible, nothing at or below it can still appear. A timestamp watermark had
no such floor. An event stamped early in a long transaction committed behind a
watermark that a concurrent sweep had already advanced, and a bulk writer that
stamps a whole chunk with one instant left a bounded page unable to step past
it, so one materialization froze the cursor for every later event.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import any_, func, literal
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session, and_, col, or_, select

from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.events.domain_events import DomainEvent
from backend.models.events.operational_map_events import OperationalMapEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.knowledge.operational_rules import (
    OperationalRule,
    OperationalRuleDispatchCursor,
)
from backend.modules.ontology.entity_survivors import fold_targets
from backend.modules.ontology.operations.merged_object_state import inherited_state_index
from backend.modules.ontology.operations.object_state import (
    active_entity_type_named,
    initial_state_for_type,
)
from backend.modules.ontology.rules.evaluate import evaluate_rule, rules_for_trigger
from backend.modules.ontology.rules.occurrence import (
    event_key,
    schedule_key,
    state_dwell_key,
)

logger = logging.getLogger(__name__)

#: Verb -> the trigger kind it wakes.
_VERB_TRIGGERS: dict[str, str] = {
    "ontology.object.state_changed": "state_entered",
    "ontology.object.property_changed": "property_changed",
    "ontology.operation.succeeded": "operation_outcome",
    "ontology.operation.failed": "operation_outcome",
    "ontology.operation.cancelled": "operation_outcome",
}

#: How far back a cold cursor starts. Short on purpose: a project that has
#: never dispatched should not wake up and fire a rule for every state change
#: in its history.
_COLD_START_LOOKBACK = timedelta(minutes=15)

#: Bound on one sweep, so a backlog is worked through over several ticks
#: rather than in one unbounded transaction.
_MAX_EVENTS_PER_SWEEP = 500

#: Bound on the stream rows one sweep scans. The page limit counts only
#: rule-waking verbs, so without it a backlog of other verbs would be walked
#: end to end in one query.
_MAX_ROWS_SCANNED_PER_SWEEP = 20_000


def _main_stream(statement: Any, project_id: uuid.UUID) -> Any:
    # Main only, as before: the sweep runs Main-scoped, so a branch's events
    # were never visible to it, and a branch runs no sweep of its own.
    return statement.where(col(OperationalMapEvent.project_id) == project_id).where(
        owned_by_clause(OperationalMapEvent, None)
    )


def _stream_tail(
    session: Session, project_id: uuid.UUID, *, recorded_before: datetime | None = None
) -> int | None:
    statement = _main_stream(select(OperationalMapEvent.sequence), project_id)
    if recorded_before is not None:
        statement = statement.where(col(OperationalMapEvent.recorded_at) < recorded_before)
    return session.exec(
        statement.order_by(col(OperationalMapEvent.sequence).desc()).limit(1)
    ).first()


def _cursor_for_project(
    session: Session, *, project_id: uuid.UUID, tenant_id: uuid.UUID | None, now: datetime
) -> OperationalRuleDispatchCursor:
    cursor = session.exec(
        select(OperationalRuleDispatchCursor).where(
            col(OperationalRuleDispatchCursor.project_id) == project_id
        )
    ).first()
    if cursor is None:
        cursor = OperationalRuleDispatchCursor(project_id=project_id, tenant_id=tenant_id)
    if cursor.last_sequence is None:
        # Cold start: the last row recorded before the lookback. Only this
        # one-time floor reads a clock; every later advance is by sequence.
        floor = _stream_tail(session, project_id, recorded_before=now - _COLD_START_LOOKBACK)
        cursor.last_sequence = floor or 0
        session.add(cursor)
        session.flush()
    return cursor


def _has_event_rules(session: Session, *, project_id: uuid.UUID) -> bool:
    return (
        session.exec(
            select(OperationalRule.id)
            .where(col(OperationalRule.project_id) == project_id)
            .where(col(OperationalRule.trigger_kind).in_(set(_VERB_TRIGGERS.values())))
            .where(col(OperationalRule.enabled).is_(True))
            .where(col(OperationalRule.archived_at).is_(None))
            .limit(1)
        ).first()
        is not None
    )


def dispatch_events_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """Wake event-driven rules for everything committed since the watermark.

    The watermark advances only in the transaction that holds the firings, so
    a crash re-serves the page rather than skipping it. Re-serving is safe
    because every event-driven occurrence keys on the event id.
    """
    now = now or datetime.now(timezone.utc)
    cursor = _cursor_for_project(session, project_id=project_id, tenant_id=tenant_id, now=now)
    watermark = cursor.last_sequence or 0
    counts = {"events": 0, "fired": 0, "skipped": 0}
    # Read the tail first. Every row at or below it has committed, so a page
    # bounded by it is final: nothing can later land behind the watermark.
    tail = _stream_tail(session, project_id)
    if tail is None or tail <= watermark:
        return counts
    if not _has_event_rules(session, project_id=project_id):
        # Nothing listens; step over the stream instead of reading it.
        cursor.last_sequence = tail
        session.add(cursor)
        return counts
    window_end = session.exec(
        _main_stream(select(OperationalMapEvent.sequence), project_id)
        .where(col(OperationalMapEvent.sequence) > watermark)
        .where(col(OperationalMapEvent.sequence) <= tail)
        .order_by(col(OperationalMapEvent.sequence))
        .offset(_MAX_ROWS_SCANNED_PER_SWEEP - 1)
        .limit(1)
    ).first()
    if window_end is not None:
        tail = window_end

    rows = list(
        session.exec(
            _main_stream(
                select(OperationalMapEvent.sequence, DomainEvent).join(
                    DomainEvent,
                    col(DomainEvent.id) == col(OperationalMapEvent.domain_event_id),
                ),
                project_id,
            )
            .where(col(OperationalMapEvent.sequence) > watermark)
            .where(col(OperationalMapEvent.sequence) <= tail)
            .where(col(DomainEvent.verb).in_(tuple(_VERB_TRIGGERS)))
            .order_by(col(OperationalMapEvent.sequence))
            .limit(_MAX_EVENTS_PER_SWEEP)
        ).all()
    )
    counts["events"] = len(rows)
    for _sequence, event in rows:
        counts_delta = _dispatch_one_event(session, event=event, project_id=project_id)
        counts["fired"] += counts_delta["fired"]
        counts["skipped"] += counts_delta["skipped"]

    # A short page read everything up to the tail, including the rows the
    # verb filter passed over; a full page stops at its last row.
    cursor.last_sequence = rows[-1][0] if len(rows) == _MAX_EVENTS_PER_SWEEP else tail
    session.add(cursor)
    return counts


def _dispatch_one_event(
    session: Session, *, event: DomainEvent, project_id: uuid.UUID
) -> dict[str, int]:
    trigger_kind = _VERB_TRIGGERS.get(event.verb)
    counts = {"fired": 0, "skipped": 0}
    if trigger_kind is None or event.asset_id is None:
        return counts
    entity = session.get(Entity, event.asset_id)
    if entity is None:
        return counts
    payload: dict[str, Any] = dict(event.payload or {})
    for rule in rules_for_trigger(
        session,
        project_id=project_id,
        trigger_kind=trigger_kind,
        entity_type=entity.entity_type,
    ):
        if not _event_matches_rule(rule, event, payload):
            continue
        result = evaluate_rule(
            session,
            rule=rule,
            entity=entity,
            occurrence_key=event_key(domain_event_id=event.id),
            event_payload=payload,
        )
        counts["fired" if result.fired else "skipped"] += 1
    return counts


def _event_matches_rule(rule: OperationalRule, event: DomainEvent, payload: dict[str, Any]) -> bool:
    """Whether this rule cares about this particular event."""
    config = rule.trigger_config or {}
    if rule.trigger_kind == "state_entered":
        wanted = config.get("state")
        return wanted is None or payload.get("to_state") == wanted
    if rule.trigger_kind == "property_changed":
        wanted = config.get("property")
        changed = payload.get("changed") or []
        return wanted is None or wanted in changed
    if rule.trigger_kind == "operation_outcome":
        wanted_outcome = config.get("outcome")
        if wanted_outcome is not None and payload.get("outcome") != wanted_outcome:
            return False
        wanted_type = config.get("operation_type_id")
        return wanted_type is None or str(payload.get("operation_type_id")) == str(wanted_type)
    return False


def sweep_dwell_rules_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    now: datetime | None = None,
) -> dict[str, int]:
    """Fire rules whose objects have sat in a state past the threshold.

    This is what expresses "no reply after three days" without a cron job that
    re-derives the world. ``state_entered_at`` is the dwell index Phase 1a
    added; before it there was no data to stand on.
    """
    now = now or datetime.now(timezone.utc)
    counts = {"fired": 0, "skipped": 0}
    for rule in rules_for_trigger(session, project_id=project_id, trigger_kind="state_dwell"):
        config = rule.trigger_config or {}
        state = config.get("state")
        threshold_seconds = int(config.get("threshold_seconds") or 0)
        if not state or threshold_seconds <= 0:
            continue
        cutoff = now - timedelta(seconds=threshold_seconds)
        rows = session.exec(
            select(OntologyObjectState, Entity)
            .where(col(OntologyObjectState.entity_id) == col(Entity.id))
            .where(col(OntologyObjectState.project_id) == project_id)
            .where(col(OntologyObjectState.state) == state)
            .where(col(OntologyObjectState.state_entered_at) <= cutoff)
            .where(col(Entity.entity_type) == rule.entity_type)
            .limit(_MAX_EVENTS_PER_SWEEP)
        ).all()
        for object_state, entity in _dwelling_after_merges(
            session,
            project_id=project_id,
            rule=rule,
            state=state,
            cutoff=cutoff,
            rows=list(rows),
        ):
            result = evaluate_rule(
                session,
                rule=rule,
                entity=entity,
                # Keyed by the entity that holds the state row, so a merge
                # that hands the row to a survivor does not make an arrival
                # that already fired look new.
                occurrence_key=state_dwell_key(
                    entity_id=object_state.entity_id,
                    state=state,
                    entered_at=object_state.state_entered_at,
                    threshold_seconds=threshold_seconds,
                ),
            )
            counts["fired" if result.fired else "skipped"] += 1
    return counts


def _dwelling_after_merges(
    session: Session,
    *,
    project_id: uuid.UUID,
    rule: OperationalRule,
    state: str,
    cutoff: datetime,
    rows: list[tuple[OntologyObjectState, Entity]],
) -> list[tuple[OntologyObjectState, Entity]]:
    """Dwell candidates once merges are followed.

    A merged-away entity is represented by its survivor: its own row is
    dropped here (the survivor is evaluated instead, never both), and a
    survivor with no row of its own dwells in the state it inherits from a
    member. A survivor with a row of its own is judged by that row alone.
    """
    folded = fold_targets(
        session, project_id=project_id, entity_ids=[entity.id for _row, entity in rows]
    )
    candidates = [(row, entity) for row, entity in rows if folded[entity.id] == entity.id]
    inherited = {
        survivor_id: row
        for survivor_id, row in inherited_state_index(
            session, project_id=project_id, tenant_id=rule.tenant_id
        ).items()
        if row.state == state and row.state_entered_at <= cutoff
    }
    if inherited:
        survivors = session.exec(
            select(Entity)
            .where(col(Entity.id).in_(list(inherited)))
            .where(col(Entity.entity_type) == rule.entity_type)
            .where(col(Entity.archived_at).is_(None))
        ).all()
        candidates.extend((inherited[survivor.id], survivor) for survivor in survivors)
    return candidates[:_MAX_EVENTS_PER_SWEEP]


def sweep_scheduled_rules_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    now: datetime | None = None,
) -> dict[str, int]:
    """Fire schedule rules whose bucket is due.

    Missed buckets are skipped, not replayed. A schedule that was down for six
    hours fires once for the current bucket; replaying stale operational
    actions is worse than skipping them, so the count that was skipped is
    logged rather than dropped silently.
    """
    from backend.modules.managed_pipelines.cron_schedule import cron_next_fire_at

    now = now or datetime.now(timezone.utc)
    counts = {"fired": 0, "skipped": 0, "missed_buckets": 0}
    for rule in rules_for_trigger(session, project_id=project_id, trigger_kind="schedule"):
        schedule = (rule.trigger_config or {}).get("schedule")
        if not schedule:
            continue
        if rule.next_fire_at is None:
            rule.next_fire_at = cron_next_fire_at(schedule, rule.timezone_name, now)
            session.add(rule)
            continue
        if rule.next_fire_at > now:
            continue

        bucket = rule.next_fire_at
        # Skip-to-latest: count what we passed over so a stalled scheduler is
        # visible rather than silently swallowed.
        missed = 0
        following = cron_next_fire_at(schedule, rule.timezone_name, bucket)
        while following <= now:
            missed += 1
            bucket = following
            following = cron_next_fire_at(schedule, rule.timezone_name, bucket)
        if missed:
            counts["missed_buckets"] += missed
            logger.warning(
                "operational rule %s skipped %d missed schedule buckets", rule.id, missed
            )

        targets = _schedule_targets(session, rule=rule, project_id=project_id)
        for entity in targets:
            result = evaluate_rule(
                session,
                rule=rule,
                entity=entity,
                occurrence_key=schedule_key(fire_bucket=bucket, entity_id=entity.id),
            )
            counts["fired" if result.fired else "skipped"] += 1

        # Advance only after the firings are in this transaction, so a crash
        # re-serves the bucket instead of losing it.
        rule.last_fired_bucket = bucket
        rule.next_fire_at = following
        session.add(rule)
    return counts


def _schedule_targets(
    session: Session, *, rule: OperationalRule, project_id: uuid.UUID
) -> list[Entity]:
    """Objects a scheduled rule fires against.

    One occurrence per (bucket, entity), so a slow or failing target cannot
    starve the rest of the set.
    """
    from backend.workers.access_context import system_access_active

    statement = (
        select(Entity)
        .where(col(Entity.project_id) == project_id)
        .where(col(Entity.entity_type) == rule.entity_type)
        .where(col(Entity.archived_at).is_(None))
        .limit(_MAX_EVENTS_PER_SWEEP)
    )
    if not system_access_active():
        statement = statement.where(
            col(Entity.id).not_in(select(func.lodge_property_hidden_entities()))
        )
    state = (rule.trigger_config or {}).get("state")
    if state:
        # A survivor with no row of its own is in the state it inherits from a
        # merged member: it is a target for that state, and never "stateless".
        inherited = inherited_state_index(session, project_id=project_id, tenant_id=rule.tenant_id)
        inherits_state = [
            survivor_id for survivor_id, row in inherited.items() if row.state == state
        ]
        in_state = or_(
            col(Entity.id).in_(
                select(OntologyObjectState.entity_id).where(col(OntologyObjectState.state) == state)
            ),
            # One array bind: a large merged project would otherwise render
            # one parameter per survivor.
            col(Entity.id) == any_(literal(inherits_state, type_=ARRAY(PG_UUID(as_uuid=True)))),
        )
        if state == _initial_state(session, rule=rule, project_id=project_id):
            # An object's state row is written lazily, on its first transition.
            # Until then it is in its type's initial state -- what every read
            # reports -- so a materialized object waiting in that state must
            # be a target, not invisible until something else touches it.
            statement = statement.where(
                or_(
                    in_state,
                    and_(
                        col(Entity.id).not_in(select(OntologyObjectState.entity_id)),
                        ~(
                            col(Entity.id)
                            == any_(literal(list(inherited), type_=ARRAY(PG_UUID(as_uuid=True))))
                        ),
                    ),
                )
            )
        else:
            statement = statement.where(in_state)
    return list(session.exec(statement).all())


def _initial_state(session: Session, *, rule: OperationalRule, project_id: uuid.UUID) -> str | None:
    entity_type = active_entity_type_named(
        session, tenant_id=rule.tenant_id, project_id=project_id, name=rule.entity_type
    )
    return initial_state_for_type(entity_type) if entity_type is not None else None


__all__ = [
    "dispatch_events_for_project",
    "sweep_dwell_rules_for_project",
    "sweep_scheduled_rules_for_project",
]
