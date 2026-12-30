"""Park a durable goal on background work, and wake it when that work ends.

The agent had two states: act, or terminate. Starting an entity-resolution
run that takes hours therefore meant polling the run's status until the
session died. One real run spent 123 of 178 tool calls on polling and still
died mid-poll.

This module adds the third state. ``park_goal_on_background_work`` moves the
goal to ``waiting``; the scheduler's agent-goal lane does not claim waiting
goals, so nothing redrives the conversation while it is parked.
``sweep_goal_waits`` is the only way back to ``active``, and it always has
one:

* the awaited work reached a terminal or action-required persisted state,
* the awaited job published a terminal ``domain_events`` row, or
* the wait deadline passed and the goal resumes with a timeout notice.

That second exit is the point. ``blocked`` sets ``continuation_not_before``
to NULL and drops out of the claim query permanently, so only a human
revives it. A lost or never-published event must not be able to do the same
thing here.

Matching is anchored to the awaited subject id, not to a moving time
window, which is what makes the sweep both idempotent and lossless. The
id is read from the indexed ``asset_kind``/``asset_id`` columns the
publisher stamps, so the sweep looks its subjects up instead of scanning
every terminal event in the window:

* Not processed twice: waking flips the goal out of ``waiting`` in the same
  transaction, so the next tick has nothing to match.
* Not missed: a subject reaches a terminal state once, so its terminal
  event stays the correct answer however late the sweep sees it. The
  ``emitted_at`` floor below is a query bound, not a correctness bound, and
  the park-time probe covers work that finished before the park landed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlmodel import Session, col, select

from backend.core.agent.goal_snapshot import load_goal, public_goal
from backend.core.agent.goal_wait_kinds import (
    ENTITY_RESOLUTION_RUN_CANCELLED_VERB,
    ENTITY_RESOLUTION_RUN_COMPLETED_VERB,
    ENTITY_RESOLUTION_RUN_EVENT_ASSET_KIND,
    ENTITY_RESOLUTION_RUN_FAILED_VERB,
    ENTITY_RESOLUTION_RUN_TERMINAL_VERBS,
    WAIT_KIND_ENTITY_RESOLUTION_RUN,
    WAIT_KIND_INPUT_REQUEST,
    WAIT_KINDS,
    SubjectState,
    WaitKind,
    WaitScope,
)
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.communications.conversations import Conversation
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project

AGENT_GOAL_WAITING = "waiting"

# How long a goal may stay parked before the sweep resumes it anyway.
DEFAULT_WAIT_TIMEOUT = timedelta(hours=6)
MIN_WAIT_TIMEOUT = timedelta(minutes=1)
MAX_WAIT_TIMEOUT = timedelta(hours=24)

# Lower bound on the events the sweep reads, measured from when the goal
# parked. Purely a query bound: subject-id matching is what decides
# correctness, and anything that finished before the park is caught by the
# terminal probe the park itself runs.
WAIT_EVENT_LOOKBEHIND = timedelta(hours=1)

# Waiting goals scanned per sweep. Far above any plausible fleet, and a
# bound rather than a silent cap: the ordering is oldest deadline first, so
# an overflowing tick still services the goals closest to timing out and
# the next tick picks up the rest.
WAIT_SWEEP_LIMIT = 500


def project_wait_scope(session: Session, project_id: uuid.UUID) -> WaitScope | None:
    project = session.get(Project, project_id)
    if project is None:
        return None
    return WaitScope(project_id=project.id, tenant_id=project.tenant_id)


def _project_scopes(session: Session, project_ids: set[uuid.UUID]) -> dict[uuid.UUID, WaitScope]:
    """Scopes for many projects in one read, for the sweep."""
    if not project_ids:
        return {}
    rows = session.scalars(select(Project).where(col(Project.id).in_(sorted(project_ids))))
    return {row.id: WaitScope(project_id=row.id, tenant_id=row.tenant_id) for row in rows}


# Recorded on a goal whose park an operator ended by hand, so the resumed
# turn knows the awaited work did not necessarily finish.
OPERATOR_ENDED_WAIT_NOTICE = (
    "The operator took over while you were parked on background work, so the "
    "wait ended early. That background work may still be running; do not poll it."
)


def release_goal_wait(
    goal: ConversationAgentGoal,
    *,
    notice: str | None = None,
) -> None:
    """Drop park state, optionally recording why the wait ended early.

    Called from every path that moves a goal out of ``waiting`` by hand
    (operator stop, operator turn, explicit resume) so no terminal or active
    goal is left carrying a condition the sweep would still try to match.
    """
    if notice is not None and goal.status == AGENT_GOAL_WAITING:
        goal.wake_notice = notice
    goal.wait_condition = None
    goal.wait_started_at = None
    goal.wait_deadline = None


def subject_condition(subjects: list[tuple[str, uuid.UUID]], *, note: str) -> dict[str, Any]:
    """The stored condition: the subject awaited now, then the ones after it."""
    kind, subject_id = subjects[0]
    spec = WAIT_KINDS[kind]
    condition: dict[str, Any] = {
        "kind": spec.kind,
        "label": spec.label,
        "subject_id": str(subject_id),
        "event_verbs": list(spec.verbs),
        "note": note.strip(),
    }
    if len(subjects) > 1:
        condition["then"] = [
            {"kind": next_kind, "subject_id": str(next_id)} for next_kind, next_id in subjects[1:]
        ]
    return condition


def cards_last(subjects: list[tuple[str, uuid.UUID]]) -> list[tuple[str, uuid.UUID]]:
    """Work before questions, so an unanswered card does not hide a finished run."""
    return sorted(subjects, key=lambda subject: subject[0] == WAIT_KIND_INPUT_REQUEST)


def waited_subjects(condition: dict[str, Any] | None) -> list[tuple[str, uuid.UUID]]:
    """Every subject a condition still waits for, the current one first."""
    if not condition:
        return []
    subjects: list[tuple[str, uuid.UUID]] = []
    for item in [condition, *(condition.get("then") or [])]:
        subject_id = _subject_id(item)
        kind = str(item.get("kind") or "")
        if subject_id is not None and kind in WAIT_KINDS:
            subjects.append((kind, subject_id))
    return subjects


@dataclass(frozen=True)
class ParkResult:
    """Outcome of a park attempt, for the tool to render to the model."""

    parked: bool
    message: str
    subject_status: str
    goal: dict[str, Any] | None
    deadline: datetime | None


@dataclass(frozen=True)
class WaitSweepStats:
    waiting_scanned: int
    woken_by_event: int
    woken_by_deadline: int
    woken_by_state: int = 0


def clamp_wait_timeout(timeout: timedelta | None) -> timedelta:
    if timeout is None:
        return DEFAULT_WAIT_TIMEOUT
    if timeout < MIN_WAIT_TIMEOUT:
        return MIN_WAIT_TIMEOUT
    if timeout > MAX_WAIT_TIMEOUT:
        return MAX_WAIT_TIMEOUT
    return timeout


def park_goal_on_background_work(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    kind: str,
    subject_id: uuid.UUID,
    note: str,
    timeout: timedelta | None = None,
) -> ParkResult:
    """Move the conversation's active goal to ``waiting``.

    Raises ``ValueError`` when the request cannot be honoured at all, and
    returns ``parked=False`` when parking would be pointless because the
    awaited work has already finished.
    """
    spec = WAIT_KINDS.get(kind)
    if spec is None:
        raise ValueError(
            f"unsupported background work kind {kind!r}; supported: "
            + ", ".join(sorted(WAIT_KINDS))
        )

    conversation = session.get(Conversation, conversation_id)
    if conversation is None:
        raise LookupError("Conversation not found")
    if not conversation.visible_in_chat_list:
        # Automation conversations are recovered by their managed-pipeline
        # run, not by the chat continuation lane, so nothing here would
        # re-invoke a parked pipeline task. Refusing to park keeps that
        # split intact instead of stranding the task run.
        raise ValueError(
            "this automation run is executed by a pipeline, which owns its own "
            "lifecycle and cannot be parked; keep working or finish the task"
        )

    goal = load_goal(session, conversation_id, for_update=True)
    if goal is None or goal.status != "active":
        raise ValueError("cannot wait because this conversation has no active goal")

    scope = project_wait_scope(session, conversation.project_id)
    if scope is None:
        raise LookupError("Project not found")
    state = spec.probe(session, subject_id, scope)
    if not state.exists:
        raise ValueError(
            f"cannot wait on {spec.label} {subject_id}: {state.description}. "
            "Check the id you were given when the work started."
        )
    if state.terminal:
        return ParkResult(
            parked=False,
            message=(
                f"Not parked: the {state.description}, so there is nothing to wait "
                f"for. Instead of waiting, {state.next_step}."
            ),
            subject_status=state.status,
            goal=public_goal(goal),
            deadline=None,
        )

    now = utcnow()
    deadline = now + clamp_wait_timeout(timeout)
    goal.status = AGENT_GOAL_WAITING
    goal.wait_condition = subject_condition([(spec.kind, subject_id)], note=note)
    goal.wait_started_at = now
    goal.wait_deadline = deadline
    goal.wake_notice = None
    goal.progress_message = f"Parked until the {spec.label} finishes."
    # Not a wait mechanism -- the sweep owns the wake. Cleared so a stale
    # timestamp cannot make a parked goal look due to any future reader.
    goal.continuation_not_before = None
    session.add(goal)
    session.commit()
    session.refresh(goal)
    return ParkResult(
        parked=True,
        message=(
            f"Parked until the {spec.label} reaches a terminal state, or until "
            f"{deadline.isoformat()} if no result arrives by then."
        ),
        subject_status=state.status,
        goal=public_goal(goal),
        deadline=deadline,
    )


def _waiting_goals(
    session: Session, conversation_id: uuid.UUID | None = None
) -> list[ConversationAgentGoal]:
    statement = select(ConversationAgentGoal).where(
        col(ConversationAgentGoal.status) == AGENT_GOAL_WAITING
    )
    if conversation_id is not None:
        statement = statement.where(col(ConversationAgentGoal.conversation_id) == conversation_id)
    return list(
        session.scalars(
            statement.order_by(col(ConversationAgentGoal.wait_deadline).asc())
            .limit(WAIT_SWEEP_LIMIT)
            # Two scheduler processes must not wake the same goal twice; the
            # loser skips the locked rows and finds nothing left to do.
            .with_for_update(skip_locked=True)
            # Goals park in whichever branch the conversation was working
            # in; the sweep runs unscoped from the scheduler and re-enters
            # each goal's own scope before writing.
            .execution_options(include_all_project_branches=True)
        )
    )


def _subject_id(condition: dict[str, Any]) -> uuid.UUID | None:
    """The awaited subject id, or ``None`` when the park recorded no usable id."""

    raw = str(condition.get("subject_id") or "")
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def _matching_events(
    session: Session,
    goals: list[ConversationAgentGoal],
) -> dict[tuple[uuid.UUID, uuid.UUID], list[DomainEvent]]:
    """Terminal events for the awaited subjects, keyed by project and subject.

    One indexed read, with the awaited ids as the predicate. There is
    deliberately no row LIMIT: the ids already bound the read -- a subject
    reaches a terminal state once, so it contributes one row -- and a LIMIT
    over a set every row of which must be matched exactly could drop the one
    event a goal is waiting for and strand it until its deadline.
    """
    verbs: set[str] = set()
    asset_kinds: set[str] = set()
    subject_ids: set[uuid.UUID] = set()
    project_ids: set[uuid.UUID] = set()
    floor: datetime | None = None
    for goal in goals:
        condition = goal.wait_condition or {}
        subject_id = _subject_id(condition)
        spec = WAIT_KINDS.get(str(condition.get("kind") or ""))
        if subject_id is None or spec is None:
            # An unknown kind cannot say what it publishes under, so it can
            # only ever leave on its deadline. Nothing to read for it.
            continue
        subject_ids.add(subject_id)
        project_ids.add(goal.project_id)
        asset_kinds.add(spec.asset_kind)
        verbs.update(
            str(verb) for verb in (condition.get("event_verbs") or []) if str(verb).strip()
        )
        started = goal.wait_started_at
        if started is not None:
            candidate = started - WAIT_EVENT_LOOKBEHIND
            floor = candidate if floor is None or candidate < floor else floor
    if not verbs or not subject_ids or not asset_kinds or not project_ids:
        return {}
    statement = (
        select(DomainEvent)
        .where(col(DomainEvent.verb).in_(sorted(verbs)))
        .where(col(DomainEvent.asset_kind).in_(sorted(asset_kinds)))
        .where(col(DomainEvent.asset_id).in_(sorted(subject_ids)))
        # A subject id is only unique within the system that minted it, and
        # nothing stops a foreign project from publishing an event carrying
        # one. Bound the read to the parked goals' own projects; the per-goal
        # check in ``sweep_goal_waits`` then pins each goal to its own.
        .where(col(DomainEvent.project_id).in_(sorted(project_ids)))
        .order_by(col(DomainEvent.emitted_at).asc(), col(DomainEvent.id).asc())
        # The awaited run may execute in a branch while the sweep runs
        # unscoped; its event carries that branch id.
        .execution_options(include_all_project_branches=True)
    )
    if floor is not None:
        statement = statement.where(col(DomainEvent.emitted_at) >= floor)
    by_subject: dict[tuple[uuid.UUID, uuid.UUID], list[DomainEvent]] = {}
    for event in session.scalars(statement):
        if event.project_id is None or event.asset_id is None:
            continue
        by_subject.setdefault((event.project_id, event.asset_id), []).append(event)
    return by_subject


def _event_in_scope(event: DomainEvent, scope: WaitScope | None) -> bool:
    """Only an event from the goal's own project/tenant may wake it.

    Cross-BRANCH matching is deliberate and stays: the awaited run often
    executes in a branch the sweep is not scoped to. Cross-PROJECT matching is
    not -- it would let a foreign event both resume a goal and flatten its
    payload into the agent's context.
    """

    if scope is None:
        return False
    return event.project_id == scope.project_id and event.tenant_id == scope.tenant_id


def _wake_notice_for_event(condition: dict[str, Any], event: DomainEvent) -> str:
    spec = WAIT_KINDS.get(str(condition.get("kind") or ""))
    if spec is not None and spec.describe_event is not None:
        return spec.describe_event(event)
    label = str(condition.get("label") or "background work")
    payload = event.payload if isinstance(event.payload, dict) else {}
    details = ", ".join(
        f"{key}: {value}"
        for key, value in sorted(payload.items())
        if isinstance(value, (str, int, float, bool)) and str(value).strip()
    )
    detail_suffix = f" Reported: {details}." if details else ""
    return (
        f"The {label} you were waiting for finished and published "
        f"{event.verb}.{detail_suffix} You were resumed automatically; "
        "continue the objective from this result."
    )


def _wake_notice_for_deadline(
    condition: dict[str, Any], waited: timedelta, state: SubjectState | None = None
) -> str:
    label = str(condition.get("label") or "background work")
    subject_id = str(condition.get("subject_id") or "unknown")
    minutes = max(int(waited.total_seconds() // 60), 0)
    if state is not None and state.awaits_person:
        return (
            f"The {state.description} after {minutes} minutes, so the wait timed out "
            "and you were resumed anyway. A person still has to decide it: tell them "
            "what it is waiting for, then wait again. Do not assume it was refused, and "
            "do not resume polling."
        )
    return (
        f"No completion event arrived for the {label} ({subject_id}) within "
        f"{minutes} minutes, so the wait timed out and you were resumed anyway. "
        "The work may still be running, may have finished without publishing, "
        "or may have died. Check its current state once before deciding what "
        "to do next, and do not resume polling."
    )


def _wait_for_next(
    session: Session, goal: ConversationAgentGoal, scope: WaitScope | None, notice: str
) -> list[str]:
    """Move on to the next awaited subject that still runs.

    Returns what finished so far. The goal keeps waiting when its condition
    still names a running subject afterwards, and is ready to wake otherwise.

    An open decision card never holds back finished work: the person may have
    answered it in words and will not come back to it. The agent is told the
    card is open and decides whether it still needs the answer.
    """
    condition = goal.wait_condition or {}
    finished = [*(condition.get("finished") or []), notice]
    running: list[tuple[str, uuid.UUID]] = []
    open_cards: list[str] = []
    for kind, subject_id in waited_subjects(condition)[1:] if scope is not None else []:
        state = WAIT_KINDS[kind].probe(session, subject_id, scope)
        if state.exists and not state.terminal:
            running.append((kind, subject_id))
            if kind == WAIT_KIND_INPUT_REQUEST:
                open_cards.append(f"The {state.description} (work id {subject_id}).")
        else:
            finished.append(f"The {state.description}; {state.next_step}.")
    if len(running) > len(open_cards):
        goal.wait_condition = {
            **subject_condition(cards_last(running), note=str(condition.get("note") or "")),
            "finished": finished,
        }
        session.add(goal)
        session.flush()
        return finished
    goal.wait_condition = None
    if open_cards:
        finished += [
            *open_cards,
            "If the person already answered that in the chat, go on without the card. If you "
            "still need it, do what you can first, then wait for it with await_background_work.",
        ]
    return finished


def _wake(
    session: Session,
    goal: ConversationAgentGoal,
    *,
    notice: str,
    progress_message: str,
    scope: WaitScope | None = None,
    timed_out: bool = False,
) -> bool:
    """Resume the goal, unless it still waits for other work. True when resumed."""
    with selected_branch_scope(goal.project_branch_id):
        if timed_out:
            finished = [*((goal.wait_condition or {}).get("finished") or []), notice]
        else:
            finished = _wait_for_next(session, goal, scope, notice)
            if goal.wait_condition is not None:
                return False
        goal.status = "active"
        goal.wake_notice = "\n".join(finished)
        goal.progress_message = progress_message
        goal.wait_condition = None
        goal.wait_started_at = None
        goal.wait_deadline = None
        # Due immediately: the agent-goal lane claims it on its next tick.
        goal.continuation_not_before = utcnow()
        session.add(goal)
        session.flush()
        return True


def sweep_goal_waits(
    session: Session, *, conversation_id: uuid.UUID | None = None
) -> WaitSweepStats:
    from backend.core.agent.goal_wait_sweep import sweep_goal_waits as sweep

    return sweep(session, conversation_id=conversation_id)


__all__ = [
    "AGENT_GOAL_WAITING",
    "OPERATOR_ENDED_WAIT_NOTICE",
    "release_goal_wait",
    "DEFAULT_WAIT_TIMEOUT",
    "ENTITY_RESOLUTION_RUN_CANCELLED_VERB",
    "ENTITY_RESOLUTION_RUN_COMPLETED_VERB",
    "ENTITY_RESOLUTION_RUN_EVENT_ASSET_KIND",
    "ENTITY_RESOLUTION_RUN_FAILED_VERB",
    "ENTITY_RESOLUTION_RUN_TERMINAL_VERBS",
    "MAX_WAIT_TIMEOUT",
    "MIN_WAIT_TIMEOUT",
    "ParkResult",
    "SubjectState",
    "WAIT_KINDS",
    "WAIT_KIND_ENTITY_RESOLUTION_RUN",
    "WAIT_KIND_INPUT_REQUEST",
    "WaitKind",
    "WaitScope",
    "WaitSweepStats",
    "cards_last",
    "clamp_wait_timeout",
    "park_goal_on_background_work",
    "project_wait_scope",
    "subject_condition",
    "sweep_goal_waits",
    "waited_subjects",
]
