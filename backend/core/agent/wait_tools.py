"""The park-and-wake tool: stop running until background work finishes."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlmodel import Session

from backend.core.agent import permissions
from backend.core.agent.contracts import Tool
from backend.core.agent.goal_wait import (
    DEFAULT_WAIT_TIMEOUT,
    MAX_WAIT_TIMEOUT,
    MIN_WAIT_TIMEOUT,
    WAIT_KIND_ENTITY_RESOLUTION_RUN,
    WAIT_KINDS,
    park_goal_on_background_work,
)
from backend.core.agent.goal_wait_kinds import WAIT_KIND_OPERATION_RUN
from backend.core.authz.capabilities import Capability
from backend.core.authz.resolver import resolve_project_authz
from backend.modules.ontology.operations.run_scope import load_operation_run


class AwaitBackgroundWorkTool(Tool):
    """Park the durable goal until a background job reaches a terminal state."""

    def __init__(
        self,
        session_factory,
        conversation_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None = None,
        user_id: uuid.UUID | None = None,
        auth_user: Any = None,
    ):
        self._session_factory = session_factory
        self._conversation_id = conversation_id
        self._project_id = project_id
        self._user_id = user_id
        self._auth_user = auth_user

    def _may_read_operation_run(self, session: Session, run_id: uuid.UUID) -> bool:
        """Whether this user may be told the run's status.

        ``control_ontology_operation`` already shows any run's status to holders
        of the read capability; its proposer was told it when filing the run.
        """
        if self._project_id is None:
            return False
        authz = resolve_project_authz(
            session, self._project_id, self._auth_user or self._user_id or ""
        )
        if authz is None:
            return False
        if Capability.OPERATION_RUN_READ.value in authz.capabilities:
            return True
        run = load_operation_run(session, run_id, project_id=self._project_id)
        return run is not None and run.proposed_by is not None and run.proposed_by == self._user_id

    def name(self) -> str:
        return "await_background_work"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Stop running until background work you already started finishes, "
                "or until a person decides a governed action you proposed. "
                "Use this instead of re-reading a job's status in a loop: the goal "
                "is parked, the run ends, and you are resumed automatically with "
                "the job's outcome when it reaches a terminal state (or when the "
                "wait times out). Requires an active goal. Only call it when the "
                "remaining work genuinely depends on that job; if there is other "
                "in-scope work you can do now, do that first."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "work_kind": {
                        "type": "string",
                        "enum": sorted(WAIT_KINDS),
                        "description": "Which kind of background job to wait for.",
                    },
                    "work_id": {
                        "type": "string",
                        "description": (
                            "Id of the job to wait for, as returned when it started "
                            f"(for {WAIT_KIND_ENTITY_RESOLUTION_RUN}, the run id; for "
                            f"{WAIT_KIND_OPERATION_RUN}, the proposed operation run id)."
                        ),
                    },
                    "reason": {
                        "type": "string",
                        "description": (
                            "One line on what you will do once the work finishes. "
                            "Recorded on the goal for the operator."
                        ),
                    },
                    "timeout_minutes": {
                        "type": "integer",
                        "description": (
                            "Optional wait ceiling. Defaults to "
                            f"{int(DEFAULT_WAIT_TIMEOUT.total_seconds() // 60)} minutes, "
                            f"clamped to {int(MAX_WAIT_TIMEOUT.total_seconds() // 60)}. "
                            "You are resumed anyway when it expires."
                        ),
                    },
                },
                "required": ["work_kind", "work_id"],
                "additionalProperties": False,
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        work_kind = str(tool_input.get("work_kind") or "").strip()
        raw_id = str(tool_input.get("work_id") or "").strip()
        reason = str(tool_input.get("reason") or "").strip()
        try:
            work_id = uuid.UUID(raw_id)
        except ValueError:
            return {
                "error": f"work_id {raw_id!r} is not a valid id",
                "retryable": False,
            }
        timeout: timedelta | None = None
        raw_timeout = tool_input.get("timeout_minutes")
        if raw_timeout is not None:
            try:
                timeout = timedelta(minutes=int(raw_timeout))
            # OverflowError included: a model that sends 1e30 gets a whole
            # number through int(), and timedelta() is what refuses it. The
            # clamp below never sees the value, so this must not escape as an
            # unhandled tool exception.
            except (TypeError, ValueError, OverflowError):
                return {
                    "error": "timeout_minutes must be a whole number of minutes",
                    "retryable": False,
                }
            if timeout < MIN_WAIT_TIMEOUT or timeout > MAX_WAIT_TIMEOUT:
                return {
                    "error": (
                        "timeout_minutes must be between "
                        f"{int(MIN_WAIT_TIMEOUT.total_seconds() // 60)} and "
                        f"{int(MAX_WAIT_TIMEOUT.total_seconds() // 60)}"
                    ),
                    "retryable": False,
                }

        with self._session_factory() as session:
            if work_kind == WAIT_KIND_OPERATION_RUN and not self._may_read_operation_run(
                session, work_id
            ):
                return {
                    "error": f"no governed action with id {work_id} is visible here",
                    "retryable": False,
                }
            try:
                result = park_goal_on_background_work(
                    session,
                    conversation_id=self._conversation_id,
                    kind=work_kind,
                    subject_id=work_id,
                    note=reason,
                    timeout=timeout,
                )
            except LookupError as exc:
                return {"error": str(exc), "retryable": False}
            except ValueError as exc:
                return {"error": str(exc), "retryable": False}

        if not result.parked:
            return {
                "parked": False,
                "work_status": result.subject_status,
                "message": result.message,
                "next_step": "Do what the message says now and continue the objective.",
                "goal": result.goal,
            }
        return {
            "parked": True,
            "work_status": result.subject_status,
            "resumes_automatically": True,
            "wait_deadline": result.deadline.isoformat() if result.deadline else None,
            "message": result.message,
            "next_step": (
                "You are parked. End this turn now with one short sentence saying "
                "what you are waiting for. Do NOT call any more tools, and do NOT "
                "check this work's status again: the host resumes you with the "
                "result when the work finishes, or resumes you with a timeout "
                "notice if nothing arrives by the deadline. Polling cannot make "
                "either happen sooner and will exhaust the run before the work ends."
            ),
            "goal": result.goal,
        }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # SESSION, not a project mutation: the only row this writes is the
        # agent's own goal, moving it from active to waiting. It changes no
        # entity, document, table, or automation, and it starts no work --
        # the job being waited on was already started by an earlier,
        # separately governed call. An approval prompt for "stop running
        # for a while" is exactly the kind of unrefusable prompt that
        # teaches operators to click through the ones that matter.
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        # SESSION calls are never gated, so there is nothing to show.
        # Declared explicitly rather than inherited: the registry requires
        # every mutating tool to state its position, so the opt-out is
        # visible here instead of inferred at startup.
        return None


__all__ = ["AwaitBackgroundWorkTool"]
