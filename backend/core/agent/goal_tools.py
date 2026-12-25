"""Conversation goal and checklist tools for persistent agent work."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm.attributes import flag_modified

from backend.core.agent import permissions
from backend.core.agent.contracts import Tool
from backend.core.agent.goal_blocking import (
    BLOCKED_TURN_THRESHOLD,
    audit_blocked_transition,
)
from backend.core.agent.goal_plan import build_plan_state
from backend.core.agent.goal_snapshot import goal_snapshot_for_conversation
from backend.core.agent.goal_state import (
    create_goal,
    load_goal,
    mark_goal_complete,
    public_goal,
)
from backend.models.communications.conversations import Conversation


class GetGoalTool(Tool):
    def __init__(self, session_factory, conversation_id: uuid.UUID):
        self._session_factory = session_factory
        self._conversation_id = conversation_id

    def name(self) -> str:
        return "get_goal"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Get the current goal for this thread, including status, budgets, "
                "token and elapsed-time usage, and remaining token budget."
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
        }

    def is_read_only(self) -> bool:
        return True

    async def execute(self, tool_input: dict) -> Any:
        _ = tool_input
        with self._session_factory() as session:
            return {"goal": goal_snapshot_for_conversation(session, self._conversation_id)}


class CreateGoalTool(Tool):
    def __init__(self, session_factory, conversation_id: uuid.UUID):
        self._session_factory = session_factory
        self._conversation_id = conversation_id

    def name(self) -> str:
        return "create_goal"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Create a goal only when explicitly requested by the user or system/developer "
                "instructions; do not infer goals from ordinary tasks. Set token_budget only "
                "when an explicit token budget is requested. Fails if an unfinished goal "
                "exists; use update_goal only for status."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "objective": {
                        "type": "string",
                        "description": (
                            "Required. The concrete objective to start pursuing. This starts a "
                            "new active goal when no goal exists or replaces the current goal "
                            "when it is complete."
                        ),
                    },
                    "token_budget": {
                        "type": "integer",
                        "description": (
                            "Optional hard cap on total tokens before the goal "
                            "pauses as budget_limited. Omit (or pass 0) for an "
                            "unbounded goal that runs until completion — the "
                            "normal case. Only set a positive cap when the "
                            "operator explicitly asked for one; a single turn "
                            "costs thousands of tokens, so small caps end the "
                            "goal almost immediately."
                        ),
                    },
                },
                "required": ["objective"],
                "additionalProperties": False,
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        objective = str(tool_input.get("objective") or "").strip()
        token_budget_raw = tool_input.get("token_budget")
        try:
            token_budget = int(token_budget_raw) if token_budget_raw is not None else None
        except (TypeError, ValueError):
            return {
                "error": (
                    "token_budget must be an integer; omit it or pass 0 for an "
                    "unbounded goal"
                ),
                "retryable": False,
            }
        with self._session_factory() as session:
            try:
                goal = create_goal(
                    session,
                    conversation_id=self._conversation_id,
                    objective=objective,
                    token_budget=token_budget,
                )
            except (LookupError, ValueError) as exc:
                return {"error": str(exc), "retryable": False}
            return {"goal": public_goal(goal)}

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # Agent run state, not project data: nothing here changes the
        # operator's entities, documents, tables, or automations, so it
        # never raises an approval prompt.
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        # SESSION calls are never gated, so there is nothing to show.
        # Declared explicitly rather than inherited: the registry
        # requires every mutating tool to state its position, so an
        # opt-out is visible here instead of inferred at startup.
        return None


class UpdateGoalTool(Tool):
    def __init__(self, session_factory, conversation_id: uuid.UUID):
        self._session_factory = session_factory
        self._conversation_id = conversation_id

    def name(self) -> str:
        return "update_goal"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Update the existing goal.\n"
                "Use this tool only to mark the goal achieved or genuinely blocked.\n"
                "Set status to `complete` only when the objective has actually been achieved "
                "and no required work remains.\n"
                "Set status to `blocked` only after a genuine blocking condition has recurred "
                "for at least three consecutive goal turns, counting the original/user-triggered "
                "turn and any automatic continuations, and the agent cannot make meaningful "
                "progress without user input or an external-state change. Blockers in the streak "
                "do not have to be identical.\n"
                "If the user resumes a goal that was previously marked `blocked`, treat the "
                "resumed run as a fresh blocked audit.\n"
                "Once the blocked threshold is satisfied, do not keep reporting that you are "
                "still blocked while leaving the goal active; set status to `blocked`.\n"
                "Do not use `blocked` merely because the work is hard, slow, uncertain, "
                "incomplete, "
                "or would benefit from clarification.\n"
                "Do not mark a goal complete merely because its budget is nearly exhausted or "
                "because you are stopping work.\n"
                "You cannot use this tool to pause, resume, budget-limit, or usage-limit a goal; "
                "those status changes are controlled by the user or system.\n"
                "When marking a budgeted goal achieved with status `complete`, report the final "
                "token usage from the tool result to the user."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["complete", "blocked"],
                        "description": (
                            "Required. Set to `complete` only when the objective is achieved and "
                            "no required work remains. Set to `blocked` only after genuine "
                            "blockers "
                            "have recurred for at least three consecutive goal turns."
                        ),
                    },
                },
                "required": ["status"],
                "additionalProperties": False,
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        status = str(tool_input.get("status") or "").strip()
        if status not in {"complete", "blocked"}:
            return {
                "error": (
                    "update_goal can only mark the active goal complete or blocked; "
                    "pause/resume state is controlled by the user or system"
                )
            }
        with self._session_factory() as session:
            conv = session.get(Conversation, self._conversation_id)
            if conv is None:
                return {"error": "Conversation not found"}
            goal = load_goal(session, self._conversation_id, for_update=True)
            if goal is None or goal.status not in {"active", "completion_pending"}:
                return {"error": "cannot update goal because this conversation has no active goal"}
            if status == "blocked":
                goal, blocked = audit_blocked_transition(
                    session,
                    goal=goal,
                    turn_number=goal.continuation_count,
                )
                if not blocked:
                    return {
                        "goal": public_goal(goal),
                        "blocked_proposal_recorded": True,
                        "message": (
                            "Goal remains active: blocked requires three consecutive blocker "
                            f"turns ({goal.blocker_turn_count}/{BLOCKED_TURN_THRESHOLD}). End this "
                            "turn; the active goal will continue automatically."
                        ),
                    }
                return {"goal": public_goal(goal)}

            if status == "complete":
                return {"goal": public_goal(mark_goal_complete(session, goal=goal, reason=""))}

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # Agent run state, not project data: nothing here changes the
        # operator's entities, documents, tables, or automations, so it
        # never raises an approval prompt.
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        # SESSION calls are never gated, so there is nothing to show.
        # Declared explicitly rather than inherited: the registry
        # requires every mutating tool to state its position, so an
        # opt-out is visible here instead of inferred at startup.
        return None


class UpdatePlanTool(Tool):
    def __init__(self, session_factory, conversation_id: uuid.UUID):
        self._session_factory = session_factory
        self._conversation_id = conversation_id

    def name(self) -> str:
        return "update_plan"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Persist the current checklist for a multi-step task.",
            "parameters": {
                "type": "object",
                "properties": {
                    "explanation": {
                        "type": "string",
                        "description": "Optional short note explaining the checklist update.",
                    },
                    "plan": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "step": {"type": "string"},
                                "status": {
                                    "type": "string",
                                    "enum": ["pending", "in_progress", "completed"],
                                },
                            },
                            "required": ["step", "status"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["plan"],
                "additionalProperties": False,
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        with self._session_factory() as session:
            conv = session.get(Conversation, self._conversation_id)
            if conv is None:
                return {"error": "Conversation not found"}
            goal = load_goal(session, self._conversation_id, for_update=True)
            active_goal = (
                goal
                if goal is not None and goal.status in {"active", "completion_pending"}
                else None
            )
            state = build_plan_state(
                tool_input,
                goal_id=str(active_goal.id) if active_goal is not None else None,
            )
            if isinstance(state, str):
                return {"error": state}
            conv.agent_plan_state = state
            flag_modified(conv, "agent_plan_state")
            session.add(conv)
            session.commit()
            return {
                "plan": state,
                "goal": public_goal(
                    goal,
                    plan_state=state if active_goal is not None else None,
                ),
            }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # Agent run state, not project data: nothing here changes the
        # operator's entities, documents, tables, or automations, so it
        # never raises an approval prompt.
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        # SESSION calls are never gated, so there is nothing to show.
        # Declared explicitly rather than inherited: the registry
        # requires every mutating tool to state its position, so an
        # opt-out is visible here instead of inferred at startup.
        return None
