"""One object, and everything that happened or could happen to it.

The rules engine, the state history, and the operation ledger each answer part
of "why is this object here and what happens next", and until now answering it
meant opening four screens and joining them by hand. That is the wrong shape
for a system organized around objects: the machinery is discoverable per
mechanism, when the question is always per object.

This module assembles the four answers into one:

``now``
    the state, when it was entered, and how long it has sat there.
``next``
    which rules are watching this object, and when the ones with a computable
    deadline will fire. Crucially this includes rules that are *disabled*,
    because "a rule exists but is switched off" is the single most common
    answer to "why did nothing happen", and a view that hid them would send a
    reader looking for a rule that was in front of them the whole time.
``history``
    the durable transition record, not the purgeable event log.
``pending``
    operation runs waiting on a human, which is the other reason an object
    looks stuck.

Read-only. Nothing here writes, and nothing here fires a rule.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlmodel import Session, col, desc, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OPEN_RUN_STATUSES,
    OntologyObjectState,
    OntologyObjectStateTransition,
    OntologyOperationEvent,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.operational_rules import OperationalRule
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_survivors import ids_answering_for
from backend.modules.ontology.operations.merged_object_state import effective_state_rows
from backend.modules.ontology.operations.protected_values import withheld_disclosure_ids

#: Transitions returned by default. The history table is append-only and a
#: long-lived object accumulates, so the view pages rather than truncating
#: silently; the caller is told the total.
DEFAULT_HISTORY_LIMIT = 50


@dataclass(frozen=True)
class RuleWatch:
    """One rule's relationship to this object right now."""

    rule_id: str
    name: str
    trigger_kind: str
    effect_kind: str
    enabled: bool
    #: Whether this rule's trigger is live for the object in its current
    #: state. A ``state_dwell`` rule for a state the object is not in is not
    #: watching it; the same rule becomes live the moment it enters.
    watching_now: bool
    #: When this rule will fire, where that is knowable. Only dwell rules have
    #: a computable deadline; the rest wait on an event that has no schedule.
    fires_at: str | None
    #: Why this rule is or is not watching, in one phrase, for the UI to show
    #: without re-deriving the trigger semantics.
    reason: str


def build_object_lifecycle(
    session: Session,
    *,
    entity: Entity,
    now: datetime | None = None,
    history_limit: int = DEFAULT_HISTORY_LIMIT,
) -> dict[str, Any]:
    """Assemble the whole lifecycle picture for one object."""
    moment = now or datetime.now(timezone.utc)
    # A merge keeps every fact under the id that carried it, so the object's
    # state, transitions and runs are those of the entity and the members it
    # shows. The state is the entity's own row, else the member's it inherits.
    # The caller was admitted to this entity only: a member whose content
    # this caller could not read on its own page is left out here too.
    members = [
        member for member in ids_answering_for(session, entity_id=entity.id) if member != entity.id
    ]
    withheld = (
        withheld_disclosure_ids(session, entity.project_id, AssetKind.ENTITY, members)
        if members
        else set()
    )
    answering_ids = [entity.id, *(member for member in members if member not in withheld)]
    object_state = effective_state_rows(
        session, project_id=entity.project_id, tenant_id=entity.tenant_id, entity_ids=[entity.id]
    ).get(entity.id)
    if object_state is not None and object_state.entity_id in withheld:
        object_state = None

    # One lookup of the kind's state names serves the current state and history.
    names = _state_display_names(session, entity=entity)
    return {
        "entity": {
            "id": str(entity.id),
            "entity_type": entity.entity_type,
            "canonical_name": entity.canonical_name,
        },
        "now": _current_state(object_state, names=names, moment=moment),
        "next": [
            asdict(watch)
            for watch in _watchers(session, entity=entity, state=object_state, moment=moment)
        ],
        "history": _history(
            session,
            entity_ids=answering_ids,
            limit=history_limit,
            names=names,
        ),
        "operation_history": _operation_history(
            session, entity_ids=answering_ids, limit=history_limit
        ),
        "pending": _open_runs(session, entity_ids=answering_ids),
    }


def _current_state(
    object_state: OntologyObjectState | None,
    *,
    names: dict[str, str],
    moment: datetime,
) -> dict[str, Any] | None:
    """The state row, plus the dwell and display name the UI would recompute."""
    if object_state is None:
        # Not every entity is in a lifecycle. Saying so explicitly is more
        # useful than an empty state that reads like a loading failure.
        return None
    entered_at = _aware(object_state.state_entered_at)
    # The state key is storage; the display name is what every other badge in
    # the product shows. Returning only the key made the same object read
    # "awaiting_review" here and "Awaiting Review" in the pill beside it.
    return {
        "state": object_state.state,
        "state_display_name": names.get(object_state.state, object_state.state),
        "previous_state": object_state.previous_state,
        "previous_state_display_name": (
            names.get(object_state.previous_state, object_state.previous_state)
            if object_state.previous_state
            else None
        ),
        "entered_at": entered_at.isoformat(),
        "dwell_seconds": max(0, int((moment - entered_at).total_seconds())),
        "updated_by_operation_run_id": (
            str(object_state.updated_by_operation_run_id)
            if object_state.updated_by_operation_run_id
            else None
        ),
    }


def _state_display_names(session: Session, *, entity: Entity) -> dict[str, str]:
    """State key to the label the rest of the product shows for it."""
    from backend.modules.ontology.operations.object_state import (
        active_entity_type_for_entity,
        state_pills_from_config,
    )

    entity_type = active_entity_type_for_entity(session, entity)
    if entity_type is None:
        return {}
    return {
        str(pill["name"]): str(pill.get("display_name") or pill["name"])
        for pill in state_pills_from_config(entity_type.operational_config)
    }


def _watchers(
    session: Session,
    *,
    entity: Entity,
    state: OntologyObjectState | None,
    moment: datetime,
) -> list[RuleWatch]:
    """Every rule that could act on this object, and whether it is live now.

    Disabled rules are included deliberately. The question this view exists to
    answer is "why is nothing happening", and a disabled rule is the answer far
    more often than a missing one.
    """
    rules = session.exec(
        select(OperationalRule)
        .where(col(OperationalRule.project_id) == entity.project_id)
        .where(col(OperationalRule.entity_type) == entity.entity_type)
        .order_by(col(OperationalRule.name))
    ).all()

    current = state.state if state is not None else None
    watches: list[RuleWatch] = []
    for rule in rules:
        watching, fires_at, reason = _watch_status(
            rule, current=current, state=state, moment=moment
        )
        if not rule.enabled:
            # An off rule is never watching, whatever its trigger says. Keep
            # the trigger's own reason out of the way of the real one.
            watching = False
            reason = "rule is disabled"
        watches.append(
            RuleWatch(
                rule_id=str(rule.id),
                name=rule.name,
                trigger_kind=rule.trigger_kind,
                effect_kind=rule.effect_kind,
                enabled=rule.enabled,
                watching_now=watching,
                fires_at=fires_at.isoformat() if fires_at else None,
                reason=reason,
            )
        )
    return watches


def _watch_status(
    rule: OperationalRule,
    *,
    current: str | None,
    state: OntologyObjectState | None,
    moment: datetime,
) -> tuple[bool, datetime | None, str]:
    """Whether one rule's trigger is live for an object in ``current``.

    Mirrors the dispatcher's matching semantics. Kept deliberately narrow: it
    reports what the trigger watches, never whether the rule's *condition*
    would pass, because evaluating a condition here would make a read path
    behave like a dry run of the engine.
    """
    config = rule.trigger_config or {}

    if rule.trigger_kind == "state_entered":
        wanted = config.get("state")
        if wanted is None:
            return True, None, "fires on entry to any state"
        if wanted == current:
            return False, None, f"already in {wanted}; fires on the next entry"
        return True, None, f"fires when this enters {wanted}"

    if rule.trigger_kind == "state_dwell":
        wanted = config.get("state")
        threshold = int(config.get("threshold_seconds") or 0)
        if not wanted or threshold <= 0:
            return False, None, "trigger is not fully configured"
        if wanted != current:
            return False, None, f"waits for {wanted}; currently {current or 'no state'}"
        if state is None:
            return False, None, "no state row to measure dwell from"
        due = _aware(state.state_entered_at) + timedelta(seconds=threshold)
        if due <= moment:
            return True, due, "threshold passed; due on the next sweep"
        return True, due, f"fires after {_humanize(timedelta(seconds=threshold))} in {wanted}"

    if rule.trigger_kind == "property_changed":
        wanted = config.get("property")
        if wanted is None:
            return True, None, "fires when any owned property changes"
        return True, None, f"fires when {wanted} changes"

    if rule.trigger_kind == "operation_outcome":
        outcome = config.get("outcome")
        if outcome is None:
            return True, None, "fires when an operation on this object concludes"
        return True, None, f"fires when an operation on this object is {outcome}"

    if rule.trigger_kind == "schedule":
        # A schedule rule is not watching this object; it wakes on a clock and
        # then selects targets. Saying so avoids implying a per-object timer.
        fires_at = _aware(rule.next_fire_at) if rule.next_fire_at else None
        return True, fires_at, "fires on a schedule, then selects matching objects"

    return False, None, f"unrecognized trigger {rule.trigger_kind}"


def _history(
    session: Session, *, entity_ids: list[uuid.UUID], limit: int, names: dict[str, str]
) -> dict[str, Any]:
    """The durable transition record for this object, newest first.

    Includes the transitions recorded under merged members, so a survivor's
    history continues the one its members built. Each state also carries the
    label the rest of the product shows for it.
    """
    statement = (
        select(OntologyObjectStateTransition)
        .where(col(OntologyObjectStateTransition.entity_id).in_(entity_ids))
        .order_by(desc(col(OntologyObjectStateTransition.entered_at)))
        .limit(limit + 1)
    )
    rows = list(session.exec(statement).all())
    # One extra row is fetched purely to answer "is there more", so a reader is
    # never shown a truncated history that looks complete.
    has_more = len(rows) > limit
    return {
        "transitions": [
            {
                "from_state": row.from_state,
                "from_state_display_name": (
                    names.get(row.from_state, row.from_state) if row.from_state else None
                ),
                "to_state": row.to_state,
                "to_state_display_name": names.get(row.to_state, row.to_state),
                "entered_at": _aware(row.entered_at).isoformat(),
                "actor_kind": row.actor_kind,
                "actor_id": str(row.actor_id) if row.actor_id else None,
                "operation_run_id": (str(row.operation_run_id) if row.operation_run_id else None),
            }
            for row in rows[:limit]
        ],
        "has_more": has_more,
    }


def _open_runs(session: Session, *, entity_ids: list[uuid.UUID]) -> list[dict[str, Any]]:
    """Operation runs on this object (or its merged members) that have not concluded."""
    statement = (
        select(OntologyOperationRun, OntologyOperationTypeDefinition)
        .join(
            OntologyOperationTypeDefinition,
            col(OntologyOperationTypeDefinition.id) == col(OntologyOperationRun.operation_type_id),
            isouter=True,
        )
        .where(col(OntologyOperationRun.target_entity_id).in_(entity_ids))
        .where(col(OntologyOperationRun.status).in_(OPEN_RUN_STATUSES))
        .order_by(desc(col(OntologyOperationRun.created_at)))
    )
    return [
        {
            "id": str(run.id),
            "status": run.status,
            "operation_type_id": str(run.operation_type_id),
            "operation_display_name": (
                operation_type.display_name
                if operation_type is not None
                else f"Operation {str(run.operation_type_id)[:8]}"
            ),
            "created_at": _aware(run.created_at).isoformat(),
            "proposed_by_kind": run.proposed_by_kind,
        }
        for run, operation_type in session.exec(statement).all()
    ]


def _operation_history(
    session: Session, *, entity_ids: list[uuid.UUID], limit: int
) -> dict[str, Any]:
    """Append-only operation audit for this object and its merged members, newest first."""
    branch_id = current_project_branch_id()
    branch_clause = owned_by_clause(OntologyOperationRun, branch_id)
    statement = (
        select(
            OntologyOperationEvent,
            OntologyOperationTypeDefinition.display_name,
        )
        .join(
            OntologyOperationRun,
            col(OntologyOperationRun.id) == col(OntologyOperationEvent.operation_run_id),
        )
        .join(
            OntologyOperationTypeDefinition,
            col(OntologyOperationTypeDefinition.id) == col(OntologyOperationRun.operation_type_id),
            isouter=True,
        )
        .where(col(OntologyOperationRun.target_entity_id).in_(entity_ids))
        .where(branch_clause)
        .order_by(desc(col(OntologyOperationEvent.created_at)))
        .limit(limit + 1)
    )
    rows = list(session.exec(statement).all())
    return {
        "events": [
            {
                "id": str(event.id),
                "operation_run_id": str(event.operation_run_id),
                "operation_display_name": display_name
                or f"Operation {str(event.operation_run_id)[:8]}",
                "kind": event.kind,
                "payload": event.payload,
                "created_at": _aware(event.created_at).isoformat(),
            }
            for event, display_name in rows[:limit]
        ],
        "has_more": len(rows) > limit,
    }


def _aware(value: datetime) -> datetime:
    """Timestamp columns are naive UTC; comparisons here are aware."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _humanize(delta: timedelta) -> str:
    seconds = int(delta.total_seconds())
    if seconds % 86400 == 0:
        days = seconds // 86400
        return f"{days} day{'s' if days != 1 else ''}"
    if seconds % 3600 == 0:
        hours = seconds // 3600
        return f"{hours} hour{'s' if hours != 1 else ''}"
    minutes = max(1, seconds // 60)
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


__all__ = [
    "DEFAULT_HISTORY_LIMIT",
    "RuleWatch",
    "build_object_lifecycle",
]
