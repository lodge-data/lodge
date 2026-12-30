"""Wait for background work: in place first, then across turns."""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import timedelta
from typing import Any

from sqlmodel import Session

from backend.core.agent import permissions, steering
from backend.core.agent.background_work import (
    Work,
    conversation_scope,
    find_work,
    resumes_by_itself,
    wait_for,
)
from backend.core.agent.contracts import Tool
from backend.core.agent.goal_wait import DEFAULT_WAIT_TIMEOUT, MAX_WAIT_TIMEOUT, MIN_WAIT_TIMEOUT
from backend.core.agent.goal_wait_kinds import WAIT_KIND_OPERATION_RUN
from backend.core.authz.capabilities import Capability
from backend.core.authz.resolver import resolve_project_authz
from backend.modules.ontology.operations.run_scope import load_operation_run

# Most imports, pipeline runs and mapping runs finish within this. Waiting for
# them inside the turn costs no model calls and hands back the result at once.
IN_PLACE_WAIT_SECONDS = 600
POLL_SECONDS = 2.0
MAX_WORK_IDS = 50


class AwaitBackgroundWorkTool(Tool):
    """Return when background work finishes, or have the host resume the chat then."""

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
                "Wait for background work to finish: pipeline runs, connector imports, table "
                "mapping runs, entity resolution runs, decision cards you posted, or governed "
                "actions waiting for a reviewer. Pass the ids you got when the work started. "
                "The call returns as soon as all of it finishes, usually within the same turn. "
                "If it takes longer, you are told to end the turn and you start again "
                "automatically with the outcome. Always use this instead of reading a status "
                "again and again. Do any other useful work first. Call it as a tool, not from "
                "the shell."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "work_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 1,
                        "maxItems": MAX_WORK_IDS,
                        "description": "Ids of the runs, imports, cards or actions to wait for.",
                    },
                    "timeout_minutes": {
                        "type": "integer",
                        "description": (
                            "Longest total wait, "
                            f"{int(MIN_WAIT_TIMEOUT.total_seconds() // 60)} to "
                            f"{int(MAX_WAIT_TIMEOUT.total_seconds() // 60)} minutes. Defaults to "
                            f"{int(DEFAULT_WAIT_TIMEOUT.total_seconds() // 60)}. You are told "
                            "when it runs out."
                        ),
                    },
                },
                "required": ["work_ids"],
                "additionalProperties": False,
            },
        }

    async def execute(self, tool_input: dict) -> Any:
        work_ids, error = _parse_ids(tool_input.get("work_ids"))
        timeout, timeout_error = _parse_timeout(tool_input.get("timeout_minutes"))
        if error or timeout_error:
            return {"error": error or timeout_error, "retryable": False}

        in_place = min(IN_PLACE_WAIT_SECONDS, timeout.total_seconds())
        give_up_at = time.monotonic() + in_place
        while True:
            work, unknown = await asyncio.to_thread(self._look, work_ids)
            if unknown:
                return {
                    "error": (
                        "no background work with these ids is visible here: "
                        + ", ".join(str(item) for item in unknown)
                        + ". Pass the id of the run itself, as returned when it started, not the "
                        "id of the pipeline, table or connector."
                    ),
                    "retryable": False,
                }
            running = [item for item in work if item.running]
            if not running:
                return {"finished": True, "work": [item.summary() for item in work]}
            if await asyncio.to_thread(steering.has_steering, self._conversation_id):
                return {
                    "finished": False,
                    "work": [item.summary() for item in work],
                    "message": (
                        "The person sent a message, so the wait stopped early. The work is still "
                        "running. Handle the message, then wait again if you still need it."
                    ),
                }
            if time.monotonic() >= give_up_at:
                break
            await asyncio.sleep(POLL_SECONDS)
        return await asyncio.to_thread(self._hand_over, work, timeout)

    def _look(self, work_ids: list[uuid.UUID]) -> tuple[list[Work], list[uuid.UUID]]:
        found: list[Work] = []
        unknown: list[uuid.UUID] = []
        with self._session_factory() as session:
            scope = conversation_scope(session, self._conversation_id)
            for work_id in work_ids:
                work = find_work(session, work_id, scope) if scope is not None else None
                if work is None or (
                    work.kind == WAIT_KIND_OPERATION_RUN
                    and not self._may_read_operation_run(session, work_id)
                ):
                    unknown.append(work_id)
                else:
                    found.append(work)
        return found, unknown

    def _hand_over(self, work: list[Work], timeout: timedelta) -> dict[str, Any]:
        summary = [item.summary() for item in work]
        running = [item for item in work if item.running]
        with self._session_factory() as session:
            if not resumes_by_itself(session, self._conversation_id):
                return {
                    "finished": False,
                    "work": summary,
                    "message": "Still running. Call await_background_work again to keep waiting.",
                }
            deadline = wait_for(
                session,
                conversation_id=self._conversation_id,
                work=running,
                note="",
                timeout=timeout,
            )
        return {
            "finished": False,
            "work": summary,
            "resumes_automatically": True,
            "wait_deadline": deadline.isoformat(),
            "message": (
                "Still running, and it will take a while. End this turn now with one short "
                "sentence saying what is running. You start again by yourself with the outcome "
                "when it finishes; the person does not have to do anything."
            ),
        }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # SESSION, not a project mutation: it only records that this chat is
        # waiting. The work itself was started by an earlier, governed call.
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        # SESSION calls are never gated; declared so the opt-out is visible.
        return None


def _parse_ids(raw: Any) -> tuple[list[uuid.UUID], str | None]:
    if not isinstance(raw, list) or not raw:
        return [], "work_ids must be a list with at least one id"
    if len(raw) > MAX_WORK_IDS:
        return [], f"work_ids holds {len(raw)} ids; wait for at most {MAX_WORK_IDS} at a time"
    ids: list[uuid.UUID] = []
    for item in raw:
        try:
            work_id = uuid.UUID(str(item).strip())
        except ValueError:
            return [], f"work id {item!r} is not a valid id"
        if work_id not in ids:
            ids.append(work_id)
    return ids, None


def _parse_timeout(raw: Any) -> tuple[timedelta, str | None]:
    if raw is None:
        return DEFAULT_WAIT_TIMEOUT, None
    try:
        timeout = timedelta(minutes=int(raw))
    # OverflowError included: 1e30 survives int(), and timedelta() refuses it.
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_WAIT_TIMEOUT, "timeout_minutes must be a whole number of minutes"
    if not MIN_WAIT_TIMEOUT <= timeout <= MAX_WAIT_TIMEOUT:
        return DEFAULT_WAIT_TIMEOUT, (
            "timeout_minutes must be between "
            f"{int(MIN_WAIT_TIMEOUT.total_seconds() // 60)} and "
            f"{int(MAX_WAIT_TIMEOUT.total_seconds() // 60)}"
        )
    return timeout, None


__all__ = ["AwaitBackgroundWorkTool"]
