"""Resume durable goals from completion events or persisted work state."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.agent.goal_wait import (
    WAIT_KINDS,
    WaitSweepStats,
    _event_in_scope,
    _matching_events,
    _project_scopes,
    _subject_id,
    _waiting_goals,
    _wake,
    _wake_notice_for_deadline,
    _wake_notice_for_event,
)
from backend.core.agent.goal_wait_kinds import SubjectState
from backend.core.agent.goal_wait_subjects import load_subject_states, tracks_subject_kind
from backend.models.base import utcnow
from backend.models.events.domain_events import DomainEvent


def sweep_goal_waits(
    session: Session, *, conversation_id: uuid.UUID | None = None
) -> WaitSweepStats:
    """Wake parked goals from an event, an authoritative state, or their deadline."""
    goals = _waiting_goals(session, conversation_id)
    if not goals:
        return WaitSweepStats(waiting_scanned=0, woken_by_event=0, woken_by_deadline=0)

    scopes = _project_scopes(session, {goal.project_id for goal in goals})
    events = _matching_events(session, goals)
    requested: dict[str, set[tuple[uuid.UUID, uuid.UUID]]] = {}
    for goal in goals:
        condition = goal.wait_condition or {}
        kind = str(condition.get("kind") or "")
        subject_id = _subject_id(condition)
        if kind in WAIT_KINDS and subject_id is not None:
            requested.setdefault(kind, set()).add((goal.project_id, subject_id))
    states = load_subject_states(session, requested, scopes)
    now = utcnow()
    woken_by_event = woken_by_deadline = woken_by_state = 0
    moved_on = False
    try:
        for goal in goals:
            condition = goal.wait_condition or {}
            kind = str(condition.get("kind") or "")
            spec = WAIT_KINDS.get(kind)
            subject_id = _subject_id(condition)
            verbs = {str(verb) for verb in (condition.get("event_verbs") or [])}
            match: DomainEvent | None = None
            if spec is not None and subject_id is not None:
                match = next(
                    (
                        event
                        for event in events.get((goal.project_id, subject_id), ())
                        if event.verb in verbs
                        and event.asset_kind == spec.asset_kind
                        and _event_in_scope(event, scopes.get(goal.project_id))
                    ),
                    None,
                )
            if match is not None:
                woken_by_event += _wake(
                    session,
                    goal,
                    notice=_wake_notice_for_event(condition, match),
                    progress_message=f"Resumed after {match.verb}.",
                    scope=scopes.get(goal.project_id),
                )
                moved_on = True
                continue
            state: SubjectState | None = None
            if spec is not None and subject_id is not None and tracks_subject_kind(kind):
                state = states.get((kind, goal.project_id, subject_id))
                if state is None or state.terminal:
                    if state is not None:
                        description = state.description
                        next_step = state.next_step
                    else:
                        description = f"{spec.label} is no longer visible"
                        next_step = (
                            "it was removed, so it has no result to read. Check whether the "
                            "objective still needs it"
                        )
                    woken_by_state += _wake(
                        session,
                        goal,
                        notice=(
                            f"The {description}. You were resumed automatically; "
                            f"{next_step}. Do not assume success."
                        ),
                        progress_message=f"Resumed after {description}.",
                        scope=scopes.get(goal.project_id),
                    )
                    moved_on = True
                    continue
            deadline = goal.wait_deadline
            if deadline is not None and deadline <= now:
                started = goal.wait_started_at or deadline
                woken_by_deadline += _wake(
                    session,
                    goal,
                    notice=_wake_notice_for_deadline(condition, now - started, state),
                    progress_message="Resumed because the background wait timed out.",
                    timed_out=True,
                )
        if moved_on or woken_by_deadline:
            session.commit()
        else:
            session.rollback()
    except Exception:
        session.rollback()
        raise
    return WaitSweepStats(
        waiting_scanned=len(goals),
        woken_by_event=woken_by_event,
        woken_by_deadline=woken_by_deadline,
        woken_by_state=woken_by_state,
    )
