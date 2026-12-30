"""``ask_user``: post a decision card and wait for the person's answer.

The agent stops guessing at choices only a person can make. The card shows
up in the person's Lodge inbox; the answer comes back to the agent:

* The tool waits in place for a bounded time, so a quick answer continues the
  same turn. If nobody answers by then it says so plainly: the card stays
  open, the agent finishes what does not depend on it and ends its turn, and
  the answer starts the chat again (see ``background_work.settle_chat_turn``).
  Calling ``ask_user`` again with ``request_id`` picks the same card back up
  instead of asking twice.
* A pipeline's agent task that runs toward a goal parks the goal on the card
  instead and is resumed with the answer in its notice.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import timedelta
from typing import Any

from pydantic import ValidationError

from backend.core.agent import permissions
from backend.core.agent.contracts import Tool
from backend.core.agent.goal_wait import WAIT_KIND_INPUT_REQUEST, park_goal_on_background_work
from backend.core.auth.base import AuthUser
from backend.models.agent_input_requests import AgentInputRequest
from backend.models.projects.projects import Project
from backend.modules.agent_input_requests.schemas import ConnectRequestCreate, InputRequestCreate
from backend.modules.agent_input_requests.service import (
    InputRequestError,
    create_input_request,
    get_input_request,
    input_request_read,
)

DEFAULT_INLINE_WAIT_SECONDS = 120
MAX_INLINE_WAIT_SECONDS = 300
POLL_INTERVAL_SECONDS = 2.0
DEFAULT_PARK_HOURS = 24

_CREATE_FIELDS = (
    "kind",
    "title",
    "body",
    "options",
    "default_value",
    "payload",
    "engagement_id",
    "connector_type",
)


class AskUserTool(Tool):
    def __init__(
        self,
        session_factory,
        *,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID,
        auth_user: AuthUser | None,
    ):
        self._session_factory = session_factory
        self._project_id = project_id
        self._user_id = user_id
        self._conversation_id = conversation_id
        self._auth_user = auth_user

    def name(self) -> str:
        return "ask_user"

    def search_hint(self) -> str | None:
        return "ask the person a question, decision card, choose confirm invite connect sign in"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": (
                "Ask the person a question you cannot answer yourself, as a decision card "
                "they answer in Lodge. Use it instead of guessing whenever a choice is the "
                "person's: pick between options (kind=choose), confirm something you "
                "inferred, such as a column mapping, with examples in payload.examples "
                "(kind=confirm), get a sentence of context (kind=free_text), add a "
                "teammate (kind=invite, prefill payload.email and payload.role), or connect a "
                "system their data lives in, such as Google Drive for a Google Sheet "
                "(kind=connect with connector_type). A connect card has a Connect button "
                "where the person signs in and picks what Lodge reads, so say in body which "
                "file or folder to pick instead of describing where to click. Never ask for "
                "passwords, API keys or other credentials in chat. You get the answer back: "
                "the tool waits up to wait_seconds, and if the person answers later you start "
                "again by yourself with the answer. To keep waiting on a card you already "
                "posted, pass its request_id instead of a new question."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "request_id": {
                        "type": "string",
                        "description": (
                            "An existing card to wait on again. Omit to ask a new question."
                        ),
                    },
                    "kind": {
                        "type": "string",
                        "enum": ["choose", "confirm", "free_text", "invite", "connect"],
                    },
                    "connector_type": {
                        "type": "string",
                        "description": (
                            "For kind=connect: the connector to connect, such as google_drive. "
                            "Use postgres_readonly for a Postgres database: the person signs "
                            "in and ticks the tables, so never ask them for table names."
                        ),
                    },
                    "title": {
                        "type": "string",
                        "description": "The question, in plain words, at most 200 characters.",
                    },
                    "body": {
                        "type": "string",
                        "description": "Context the person needs to answer well.",
                    },
                    "options": {
                        "type": "array",
                        "description": "For kind=choose: two or more options.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "value": {"type": "string"},
                                "label": {"type": "string"},
                                "description": {"type": "string"},
                            },
                            "required": ["value", "label"],
                            "additionalProperties": False,
                        },
                    },
                    "default_value": {
                        "description": (
                            "Suggested answer: an option value (choose), true/false "
                            "(confirm) or text (free_text)."
                        ),
                    },
                    "payload": {
                        "type": "object",
                        "description": (
                            "Extra data the card renders: examples (list of flat objects) "
                            "for confirm, email and role for invite."
                        ),
                    },
                    "engagement_id": {
                        "type": "string",
                        "description": (
                            "Engagement the question belongs to. Defaults to the active one."
                        ),
                    },
                    "wait_seconds": {
                        "type": "integer",
                        "description": (
                            "How long to wait in place for the answer "
                            f"(0 to {MAX_INLINE_WAIT_SECONDS}, "
                            f"default {DEFAULT_INLINE_WAIT_SECONDS})."
                        ),
                    },
                },
                "additionalProperties": False,
            },
        }

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        # SESSION: the card is the agent asking, not a change to the
        # operator's data. Prompting the operator to approve a question that
        # is itself addressed to them would be a prompt nobody can refuse.
        return permissions.SESSION

    def preview(self, tool_input: dict[str, Any]) -> None:
        # SESSION calls are never gated; declared so the opt-out is visible.
        return None

    async def execute(self, tool_input: dict) -> Any:
        # Signing in and picking files takes longer than answering a question.
        connecting = tool_input.get("kind") == "connect"
        wait_seconds = tool_input.get(
            "wait_seconds", MAX_INLINE_WAIT_SECONDS if connecting else DEFAULT_INLINE_WAIT_SECONDS
        )
        if (
            not isinstance(wait_seconds, int)
            or isinstance(wait_seconds, bool)
            or not 0 <= wait_seconds <= MAX_INLINE_WAIT_SECONDS
        ):
            return {
                "error": f"wait_seconds must be a whole number from 0 to {MAX_INLINE_WAIT_SECONDS}",
                "retryable": False,
            }
        raw_request_id = tool_input.get("request_id")
        if raw_request_id:
            try:
                request_id = uuid.UUID(str(raw_request_id))
            except ValueError:
                return {
                    "error": f"request_id {raw_request_id!r} is not a valid id",
                    "retryable": False,
                }
            card = self._load(request_id)
            if card is None:
                return {
                    "error": "no decision card with that id in this project",
                    "retryable": False,
                }
        else:
            created = self._create(tool_input)
            if "error" in created:
                return created
            card = created["card"]
        if card["status"] != "pending":
            return self._closed_result(card)
        parked = self._try_park(uuid.UUID(card["id"]))
        if parked is not None:
            return {"request": card, **parked}
        return await self._wait_inline(uuid.UUID(card["id"]), wait_seconds)

    def _create(self, tool_input: dict) -> dict[str, Any]:
        try:
            model = (
                ConnectRequestCreate if tool_input.get("kind") == "connect" else InputRequestCreate
            )
            draft = model.model_validate(
                {key: tool_input[key] for key in _CREATE_FIELDS if key in tool_input}
            )
        except ValidationError as exc:
            problems = exc.errors(include_url=False, include_context=False)
            return {
                "error": f"invalid question: {problems}",
                "retryable": False,
            }
        with self._session_factory() as session:
            project = session.get(Project, self._project_id)
            if project is None:
                return {"error": "Project not found", "retryable": False}
            try:
                row = create_input_request(
                    session,
                    project=project,
                    draft=draft,
                    requested_by_user_id=self._user_id,
                    requested_by_api_key_id=None,
                    requested_via="in_app_agent",
                    conversation_id=self._conversation_id,
                    actor=self._auth_user,
                )
            except InputRequestError as exc:
                session.rollback()
                return {"error": str(exc), "retryable": False}
            session.commit()
            session.refresh(row)
            return {"card": input_request_read(row)}

    def _load(self, request_id: uuid.UUID) -> dict[str, Any] | None:
        with self._session_factory() as session:
            project = session.get(Project, self._project_id)
            if project is None:
                return None
            row: AgentInputRequest | None = get_input_request(
                session, project=project, request_id=request_id
            )
            return input_request_read(row) if row is not None else None

    def _try_park(self, request_id: uuid.UUID) -> dict[str, Any] | None:
        """Park the goal on the card, or ``None`` when this run cannot park."""

        with self._session_factory() as session:
            try:
                result = park_goal_on_background_work(
                    session,
                    conversation_id=self._conversation_id,
                    kind=WAIT_KIND_INPUT_REQUEST,
                    subject_id=request_id,
                    note="waiting for the person to answer a decision card",
                    timeout=timedelta(hours=DEFAULT_PARK_HOURS),
                )
            except (LookupError, ValueError):
                session.rollback()
                return None
        if not result.parked:
            return None
        return {
            "parked": True,
            "resumes_automatically": True,
            "wait_deadline": result.deadline.isoformat() if result.deadline else None,
            "message": "The question is in the person's Lodge inbox. " + result.message,
            "next_step": (
                "End this turn now with one short sentence telling the person what you "
                "asked and that it is waiting in Lodge. Do not call more tools and do not "
                "check the card again: you are resumed with the answer when it arrives."
            ),
            "goal": result.goal,
        }

    async def _wait_inline(self, request_id: uuid.UUID, wait_seconds: int) -> dict[str, Any]:
        deadline = time.monotonic() + wait_seconds
        while True:
            card = self._load(request_id)
            if card is None:
                return {"error": "the decision card is no longer visible", "retryable": False}
            if card["status"] != "pending":
                return self._closed_result(card)
            if time.monotonic() >= deadline:
                return {
                    "request": card,
                    "answered": False,
                    "timed_out": True,
                    "message": (
                        f"No answer within {wait_seconds} seconds. The card stays open in the "
                        "person's Lodge inbox. Continue any work that does not depend on it, "
                        "then end the turn with one sentence saying what you asked. When they "
                        "answer you start again by yourself with the answer. Do not ask the "
                        "question again."
                    ),
                }
            await asyncio.sleep(POLL_INTERVAL_SECONDS)

    @staticmethod
    def _closed_result(card: dict[str, Any]) -> dict[str, Any]:
        if card["status"] == "dismissed":
            return {
                "request": card,
                "answered": False,
                "dismissed": True,
                "message": (
                    "The person dismissed this card without answering. Do not ask the same "
                    "question again; continue without it or record why you cannot."
                ),
            }
        return {
            "request": card,
            "answered": True,
            "answer": card["answer"],
            "message": "The person answered. Continue using this answer.",
        }


__all__ = ["AskUserTool"]
