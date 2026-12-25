"""Park-and-wake behaviour for durable goals waiting on background work."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

from sqlmodel import Session, select

from backend.core.agent.goal_snapshot import load_goal
from backend.core.agent.goal_state import (
    account_goal_usage,
    claim_due_goal_continuations,
    create_goal,
    resume_goal_for_user_turn,
    stop_active_goal,
)
from backend.core.agent.goal_wait import (
    AGENT_GOAL_WAITING,
    ENTITY_RESOLUTION_RUN_COMPLETED_VERB,
    ENTITY_RESOLUTION_RUN_EVENT_ASSET_KIND,
    WAIT_KIND_ENTITY_RESOLUTION_RUN,
    WAIT_KINDS,
    sweep_goal_waits,
)
from backend.core.agent.loop.goal_continuation import (
    GoalContinuationController,
    goal_continuation_context,
)
from backend.core.agent.loop.runner_support import _goal_event_from_tool_result
from backend.core.agent.registry import ConversationContext, ToolRegistry
from backend.core.agent.wait_tools import AwaitBackgroundWorkTool
from backend.core.ops.tasks.system.agent_goal_waits import run_scheduled_agent_goal_waits
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.communications.conversations import Conversation
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.projects.projects import Project


def _run(coro):
    return asyncio.run(coro)


def _conversation_with_goal(
    db_session: Session,
    project: Project,
    admin_user: User,
    *,
    visible_in_chat_list: bool = True,
) -> Conversation:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Background wait",
        visible_in_chat_list=visible_in_chat_list,
    )
    db_session.add(conversation)
    db_session.commit()
    create_goal(
        db_session,
        conversation_id=conversation.id,
        objective="Resolve every Person entity and report the merges",
        token_budget=None,
    )
    return conversation


def _resolution_run(
    db_session: Session,
    project: Project,
    *,
    status: str = RESOLUTION_RUN_RUNNING,
) -> EntityResolutionRun:
    existing = db_session.exec(
        select(EntityResolutionContract).where(EntityResolutionContract.project_id == project.id)
    ).first()
    contract = existing or EntityResolutionContract(
        project_id=project.id,
        entity_type_name="Person",
        tenant_id=project.tenant_id,
    )
    db_session.add(contract)
    db_session.commit()
    run = EntityResolutionRun(
        project_id=project.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name="Person",
        status=status,
        tenant_id=project.tenant_id,
    )
    db_session.add(run)
    db_session.commit()
    return run


def _park(
    session_factory,
    conversation: Conversation,
    run: EntityResolutionRun,
    **overrides,
) -> dict:
    tool = AwaitBackgroundWorkTool(session_factory, conversation.id)
    payload = {
        "work_kind": WAIT_KIND_ENTITY_RESOLUTION_RUN,
        "work_id": str(run.id),
        "reason": "Report the merges once resolution finishes",
    }
    payload.update(overrides)
    return _run(tool.execute(payload))


def _terminal_event(
    db_session: Session,
    project: Project,
    run: EntityResolutionRun,
    *,
    verb: str = ENTITY_RESOLUTION_RUN_COMPLETED_VERB,
    subject_id: str | None = None,
    asset_kind: str | None = ENTITY_RESOLUTION_RUN_EVENT_ASSET_KIND,
) -> DomainEvent:
    event = DomainEvent(
        verb=verb,
        project_id=project.id,
        tenant_id=project.tenant_id,
        # The indexed columns the publisher stamps, and what the sweep matches
        # on. The payload copy stays because consumers read it.
        asset_kind=asset_kind,
        asset_id=uuid.UUID(subject_id) if subject_id else run.id,
        payload={
            "run_id": subject_id or str(run.id),
            "project_id": str(project.id),
            "entity_type_name": "Person",
            "status": RESOLUTION_RUN_COMPLETED,
        },
    )
    db_session.add(event)
    db_session.commit()
    return event


def test_parking_moves_the_goal_into_waiting(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)

    result = _park(session_factory, conversation, run)

    assert result["parked"] is True
    assert result["resumes_automatically"] is True
    assert "Do NOT" in result["next_step"]
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    db_session.refresh(goal)
    assert goal.status == AGENT_GOAL_WAITING
    assert goal.wait_condition is not None
    assert goal.wait_condition["subject_id"] == str(run.id)
    assert goal.wait_deadline is not None
    assert goal.continuation_not_before is None


def test_heartbeat_does_not_wake_a_parked_goal(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)
    _park(session_factory, conversation, run)

    assert claim_due_goal_continuations(db_session) == []

    # Usage accounting is the path that overwrites continuation_not_before
    # on a live run; it must not resurrect a parked goal either.
    account_goal_usage(
        session_factory,
        conversation_id=conversation.id,
        tokens=500,
        elapsed_seconds=5,
    )
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    db_session.refresh(goal)
    assert goal.status == AGENT_GOAL_WAITING
    assert goal.continuation_not_before is None
    assert claim_due_goal_continuations(db_session) == []


def test_matching_event_makes_the_goal_claimable_again(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)
    _park(session_factory, conversation, run)
    _terminal_event(db_session, project, run)

    stats = sweep_goal_waits(db_session)

    assert (stats.woken_by_event, stats.woken_by_deadline) == (1, 0)
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    db_session.refresh(goal)
    assert goal.status == "active"
    assert goal.wait_condition is None
    assert goal.wake_notice is not None
    assert ENTITY_RESOLUTION_RUN_COMPLETED_VERB in goal.wake_notice
    assert "status: completed" in goal.wake_notice
    assert claim_due_goal_continuations(db_session) == [goal.id]

    # Idempotent: the goal left ``waiting`` in the same transaction, so a
    # second sweep has nothing to match.
    assert sweep_goal_waits(db_session).woken_by_event == 0


def test_unrelated_event_leaves_the_goal_parked(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)
    _park(session_factory, conversation, run)
    _terminal_event(db_session, project, run, subject_id=str(uuid.uuid4()))

    stats = sweep_goal_waits(db_session)

    assert (stats.woken_by_event, stats.woken_by_deadline) == (0, 0)
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    db_session.refresh(goal)
    assert goal.status == AGENT_GOAL_WAITING


def test_deadline_rescues_a_goal_whose_event_never_arrives(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)
    _park(session_factory, conversation, run)
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    goal.wait_started_at = utcnow() - timedelta(hours=7)
    goal.wait_deadline = utcnow() - timedelta(minutes=1)
    db_session.add(goal)
    db_session.commit()

    run_scheduled_agent_goal_waits(db_session)

    db_session.refresh(goal)
    assert goal.status == "active"
    assert goal.wait_condition is None
    assert goal.wake_notice is not None
    assert "timed out" in goal.wake_notice
    assert claim_due_goal_continuations(db_session) == [goal.id]


def test_wake_notice_reaches_the_resumed_model_context_then_clears(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)
    _park(session_factory, conversation, run)
    _terminal_event(db_session, project, run)
    sweep_goal_waits(db_session)

    from backend.core.agent.goal_snapshot import goal_snapshot_for_conversation

    snapshot = goal_snapshot_for_conversation(db_session, conversation.id)
    assert snapshot is not None
    context = goal_continuation_context(snapshot, resumed=True)
    assert "<background_work_result>" in context
    assert "entity_type_name: Person" in context

    account_goal_usage(
        session_factory,
        conversation_id=conversation.id,
        tokens=100,
        elapsed_seconds=1,
    )
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    db_session.refresh(goal)
    assert goal.wake_notice is None


def test_parking_is_refused_when_the_work_already_finished(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project, status=RESOLUTION_RUN_COMPLETED)

    result = _park(session_factory, conversation, run)

    assert result["parked"] is False
    assert result["work_status"] == RESOLUTION_RUN_COMPLETED
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    db_session.refresh(goal)
    assert goal.status == "active"


def test_parking_is_refused_for_unknown_work_and_automation_conversations(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _conversation_with_goal(db_session, project, admin_user)
    missing = _run(
        AwaitBackgroundWorkTool(session_factory, conversation.id).execute(
            {
                "work_kind": WAIT_KIND_ENTITY_RESOLUTION_RUN,
                "work_id": str(uuid.uuid4()),
            }
        )
    )
    assert "error" in missing

    malformed = _run(
        AwaitBackgroundWorkTool(session_factory, conversation.id).execute(
            {"work_kind": WAIT_KIND_ENTITY_RESOLUTION_RUN, "work_id": "not-an-id"}
        )
    )
    assert "error" in malformed

    automation = _conversation_with_goal(
        db_session,
        project,
        admin_user,
        visible_in_chat_list=False,
    )
    run = _resolution_run(db_session, project)
    refused = _park(session_factory, automation, run)
    assert "error" in refused
    assert "automation" in refused["error"]
    automation_goal = load_goal(db_session, automation.id)
    assert automation_goal is not None
    db_session.refresh(automation_goal)
    assert automation_goal.status == "active"


def _other_project(db_session: Session, admin_user: User) -> Project:
    other = Project(name="Someone else's project", owner_id=admin_user.id)
    db_session.add(other)
    db_session.commit()
    db_session.refresh(other)
    return other


def test_parking_refuses_a_run_owned_by_another_project(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """The probe reads by primary key, so it must assert ownership itself.

    The refusal is also the same text a nonexistent id gets: distinguishing
    them would make this tool an existence-and-status oracle for other
    tenants' runs.
    """

    conversation = _conversation_with_goal(db_session, project, admin_user)
    foreign = _other_project(db_session, admin_user)
    foreign_run = _resolution_run(db_session, foreign)

    refused = _park(session_factory, conversation, foreign_run)

    assert "error" in refused
    assert "Person" not in refused["error"]
    assert RESOLUTION_RUN_RUNNING not in refused["error"]
    unknown_id = uuid.uuid4()
    missing = _run(
        AwaitBackgroundWorkTool(session_factory, conversation.id).execute(
            {
                "work_kind": WAIT_KIND_ENTITY_RESOLUTION_RUN,
                "work_id": str(unknown_id),
            }
        )
    )
    # Identical text once the id is removed: a caller cannot tell "no such
    # run" from "someone else's run".
    assert refused["error"].replace(str(foreign_run.id), "<id>") == missing["error"].replace(
        str(unknown_id), "<id>"
    )
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    db_session.refresh(goal)
    assert goal.status == "active"


def test_event_from_another_project_does_not_wake_the_goal(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """A subject id is only unique within the system that minted it."""

    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)
    _park(session_factory, conversation, run)
    foreign = _other_project(db_session, admin_user)
    _terminal_event(db_session, foreign, run)

    stats = sweep_goal_waits(db_session)

    assert (stats.woken_by_event, stats.woken_by_deadline) == (0, 0)
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    db_session.refresh(goal)
    assert goal.status == AGENT_GOAL_WAITING
    assert goal.wake_notice is None

    # The goal's own project publishing the same terminal state still wakes it.
    _terminal_event(db_session, project, run)
    assert sweep_goal_waits(db_session).woken_by_event == 1


def test_an_unrepresentable_timeout_is_a_tool_error_not_a_crash(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """``timedelta`` raises OverflowError, which the clamp never sees."""

    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)

    result = _park(session_factory, conversation, run, timeout_minutes=1e30)

    assert result["error"] == "timeout_minutes must be a whole number of minutes"
    assert result["retryable"] is False
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    db_session.refresh(goal)
    assert goal.status == "active"


def test_operator_turn_and_stop_both_release_a_parked_goal(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)
    _park(session_factory, conversation, run)

    resumed = resume_goal_for_user_turn(db_session, conversation_id=conversation.id)
    assert resumed is not None
    assert resumed.status == "active"
    assert resumed.wait_condition is None
    assert resumed.wake_notice is not None

    _park(session_factory, conversation, run)
    stopped = stop_active_goal(
        db_session,
        conversation_id=conversation.id,
        reason="operator ended the run",
    )
    assert stopped is not None
    assert stopped.status == "stopped"
    assert stopped.wait_condition is None


def test_parking_releases_the_loop_from_demanding_continuation(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)
    controller = GoalContinuationController(
        {
            "id": "goal-1",
            "objective": "Resolve every Person entity",
            "status": "active",
        },
        None,
        None,
    )
    assert controller.idle_context() is not None

    result = _park(session_factory, conversation, run)
    goal_event = _goal_event_from_tool_result("await_background_work", result)
    assert goal_event is not None
    controller.observe_tool_goal(goal_event["goal"], cumulative_tokens=10)

    assert controller.active_goal is None
    assert controller.idle_context() is None


def test_awaited_verbs_and_asset_kind_match_the_publisher_exactly(
    db_session: Session,
    project: Project,
) -> None:
    """The matcher is useless if it waits on a verb or asset kind nothing emits."""
    from backend.modules.ontology.identity_resolution.runs.run_events import (
        RESOLUTION_RUN_CANCELLED_EVENT,
        RESOLUTION_RUN_COMPLETED_EVENT,
        RESOLUTION_RUN_EVENT_ASSET_KIND,
        RESOLUTION_RUN_FAILED_EVENT,
    )

    spec = WAIT_KINDS[WAIT_KIND_ENTITY_RESOLUTION_RUN]
    assert set(spec.verbs) == {
        RESOLUTION_RUN_COMPLETED_EVENT,
        RESOLUTION_RUN_FAILED_EVENT,
        RESOLUTION_RUN_CANCELLED_EVENT,
    }
    assert spec.asset_kind == RESOLUTION_RUN_EVENT_ASSET_KIND


def test_the_publisher_stamps_the_columns_the_sweep_matches_on(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """End to end through the real publisher, not a hand-built event row.

    The sweep reads ``asset_kind``/``asset_id`` because they are indexed and
    the payload is not. That only works if the publisher stamps them, so this
    parks a goal, drives the run to a terminal state through
    ``publish_resolution_run_terminal_event``, and asserts the goal woke.
    """

    from backend.modules.ontology.identity_resolution.runs.run_events import (
        publish_resolution_run_terminal_event,
    )

    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)
    _park(session_factory, conversation, run)

    run.status = RESOLUTION_RUN_COMPLETED
    db_session.add(run)
    publish_resolution_run_terminal_event(db_session, run=run)
    db_session.commit()

    published = db_session.exec(
        select(DomainEvent)
        .where(DomainEvent.verb == ENTITY_RESOLUTION_RUN_COMPLETED_VERB)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert published.asset_kind == ENTITY_RESOLUTION_RUN_EVENT_ASSET_KIND
    assert published.asset_id == run.id

    assert sweep_goal_waits(db_session).woken_by_event == 1


def test_an_event_without_the_asset_columns_does_not_wake_the_goal(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """Matching is on the indexed columns only; a payload-only echo is not a wake.

    A run id repeated inside some other verb's payload used to be enough,
    which is the same reason the sweep had to read every terminal event in
    the window instead of looking its subjects up.
    """

    conversation = _conversation_with_goal(db_session, project, admin_user)
    run = _resolution_run(db_session, project)
    _park(session_factory, conversation, run)
    _terminal_event(db_session, project, run, asset_kind=None)

    stats = sweep_goal_waits(db_session)

    assert (stats.woken_by_event, stats.woken_by_deadline) == (0, 0)
    goal = load_goal(db_session, conversation.id)
    assert goal is not None
    db_session.refresh(goal)
    assert goal.status == AGENT_GOAL_WAITING


def test_tool_registers_against_a_real_registry(session_factory) -> None:
    registry = ToolRegistry()
    tool = AwaitBackgroundWorkTool(session_factory, uuid.uuid4())

    registry.register_core(tool)

    names = {entry.name() for entry in registry.manifest(ConversationContext())}
    assert "await_background_work" in names
    routed = {
        entry.name()
        for entry in registry.manifest(ConversationContext(request_text="resolve the people"))
    }
    assert "await_background_work" in routed
