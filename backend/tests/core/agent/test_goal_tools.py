from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

from sqlmodel import Session

from backend.core.agent.goal_state import (
    account_goal_usage,
    claim_due_goal_continuations,
    create_goal,
    load_agent_goal_state,
    mark_goal_complete,
    resume_goal,
)
from backend.core.agent.goal_tools import (
    CreateGoalTool,
    GetGoalTool,
    UpdateGoalTool,
    UpdatePlanTool,
)
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.communications.conversations import Conversation
from backend.models.projects.projects import Project


def _run(coro):
    return asyncio.run(coro)


def test_goal_tools_persist_goal_and_plan(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conv = Conversation(
        id=uuid.uuid4(),
        project_id=project.id,
        user_id=admin_user.id,
        title="Goal test",
    )
    db_session.add(conv)
    db_session.commit()

    create = CreateGoalTool(session_factory, conv.id)
    get = GetGoalTool(session_factory, conv.id)
    update = UpdateGoalTool(session_factory, conv.id)
    plan = UpdatePlanTool(session_factory, conv.id)

    objective_description = create.schema()["parameters"]["properties"]["objective"]["description"]
    assert "concrete objective" in objective_description

    created = _run(create.execute({"objective": "Code every document"}))
    assert created["goal"]["status"] == "active"
    assert load_agent_goal_state(session_factory, conv.id)["objective"] == "Code every document"

    duplicate = _run(create.execute({"objective": "Start another goal"}))
    assert "unfinished goal" in duplicate["error"]

    plan_result = _run(
        plan.execute(
            {
                "explanation": "Checkpoint one record at a time.",
                "plan": [
                    {"step": "List uncoded documents", "status": "completed"},
                    {"step": "Code remaining documents", "status": "in_progress"},
                ],
            }
        )
    )
    assert plan_result["plan"]["plan"][1]["status"] == "in_progress"

    current = _run(get.execute({}))
    assert current["goal"]["objective"] == "Code every document"
    assert current["goal"]["plan_state"] == plan_result["plan"]
    assert current["goal"]["progress_message"] is None
    account_goal_usage(
        session_factory,
        conversation_id=conv.id,
        tokens=500,
        elapsed_seconds=1,
    )

    _run(
        plan.execute(
            {
                "plan": [
                    {"step": "List uncoded documents", "status": "completed"},
                    {"step": "Code remaining documents", "status": "completed"},
                ],
            }
        )
    )
    completed = _run(
        update.execute({"status": "complete", "reason": "workspace status has zero uncoded docs"})
    )
    assert completed["goal"]["status"] == "complete"
    assert load_agent_goal_state(session_factory, conv.id)["status"] == "complete"


def test_update_plan_rejects_legacy_shadow_state(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conv = Conversation(project_id=project.id, user_id=admin_user.id, title="Plan validation")
    db_session.add(conv)
    db_session.commit()
    _run(CreateGoalTool(session_factory, conv.id).execute({"objective": "Process every document"}))

    result = _run(
        UpdatePlanTool(session_factory, conv.id).execute(
            {
                "plan": [{"step": "Process documents", "status": "in_progress"}],
                "work_state": {"completed_units": 19},
            }
        )
    )

    assert result == {"error": "unsupported plan fields: work_state"}


def test_active_goal_plan_uses_only_a_simple_checklist(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conv = Conversation(project_id=project.id, user_id=admin_user.id, title="Simple plan")
    db_session.add(conv)
    db_session.commit()
    _run(CreateGoalTool(session_factory, conv.id).execute({"objective": "Process every record"}))

    result = _run(
        UpdatePlanTool(session_factory, conv.id).execute(
            {"plan": [{"step": "Process every record", "status": "in_progress"}]}
        )
    )

    assert result["plan"]["plan"] == [{"step": "Process every record", "status": "in_progress"}]
    assert set(UpdatePlanTool(session_factory, conv.id).schema()["parameters"]["properties"]) == {
        "explanation",
        "plan",
    }


def test_update_plan_does_not_rewrite_completed_goal_progress(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conv = Conversation(project_id=project.id, user_id=admin_user.id, title="Terminal goal")
    db_session.add(conv)
    db_session.commit()
    goal = create_goal(
        db_session,
        conversation_id=conv.id,
        objective="Finish the work",
        token_budget=None,
    )
    mark_goal_complete(db_session, goal=goal, reason="verified")

    result = _run(
        UpdatePlanTool(session_factory, conv.id).execute(
            {
                "plan": [{"step": "Plan unrelated work", "status": "in_progress"}],
            }
        )
    )

    assert result["goal"]["progress_message"] == "Goal completed and verified."
    assert result["goal"].get("plan_state") is None


def test_model_goal_tool_accepts_only_an_explicit_positive_budget(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conv = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Budget range",
    )
    db_session.add(conv)
    db_session.commit()

    tool = CreateGoalTool(session_factory, conv.id)
    assert "token_budget" in tool.schema()["parameters"]["properties"]
    result = _run(tool.execute({"objective": "Use the requested budget", "token_budget": 1}))

    assert result["goal"]["token_budget"] == 1


def test_goal_can_complete_directly_after_creation(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conv = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Direct completion",
    )
    db_session.add(conv)
    db_session.commit()
    _run(CreateGoalTool(session_factory, conv.id).execute({"objective": "Finish the task"}))

    result = _run(UpdateGoalTool(session_factory, conv.id).execute({"status": "complete"}))

    assert result["goal"]["status"] == "complete"
    assert load_agent_goal_state(session_factory, conv.id)["status"] == "complete"

def test_goal_usage_budget_is_durable_and_stops_continuation(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    conv = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Budget test",
    )
    db_session.add(conv)
    db_session.commit()
    goal = create_goal(
        db_session,
        conversation_id=conv.id,
        objective="Finish the audit",
        token_budget=100,
    )

    state = account_goal_usage(
        session_factory,
        conversation_id=conv.id,
        tokens=100,
        elapsed_seconds=7,
    )

    assert state is not None
    assert state["status"] == "budget_limited"
    assert state["tokens_used"] == 100
    assert state["time_used_seconds"] == 7
    assert state["remaining_tokens"] == 0
    assert goal.token_budget == 100
    resumed = resume_goal(
        db_session,
        conversation_id=conv.id,
        additional_token_budget=50,
    )
    assert resumed.status == "active"
    assert resumed.token_budget == 150


def test_new_goal_preserves_terminal_goal_history(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    from sqlmodel import select

    from backend.models.communications.agent_goals import ConversationAgentGoal

    conv = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="History test",
    )
    db_session.add(conv)
    db_session.commit()
    first = create_goal(
        db_session,
        conversation_id=conv.id,
        objective="First objective",
        token_budget=None,
    )
    mark_goal_complete(db_session, goal=first, reason="verified")
    second = create_goal(
        db_session,
        conversation_id=conv.id,
        objective="Second objective",
        token_budget=None,
    )

    rows = db_session.exec(
        select(ConversationAgentGoal).where(ConversationAgentGoal.conversation_id == conv.id)
    ).all()
    assert len(rows) == 2
    assert second.id != first.id
    assert {row.objective for row in rows} == {"First objective", "Second objective"}


def test_chat_recovery_does_not_claim_managed_pipeline_conversations(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conv = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Automation transcript",
        visible_in_chat_list=False,
    )
    db_session.add(conv)
    db_session.commit()
    goal = create_goal(
        db_session,
        conversation_id=conv.id,
        objective="Produce the governed output",
        token_budget=None,
    )
    goal.continuation_not_before = utcnow() - timedelta(seconds=1)
    db_session.add(goal)
    db_session.commit()

    assert claim_due_goal_continuations(db_session) == []
