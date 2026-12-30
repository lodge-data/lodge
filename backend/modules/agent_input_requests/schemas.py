"""Wire shapes for decision cards, shared by the REST routes and ``ask_user``.

One model validates the create body everywhere, so an external agent (API
key or MCP), the in-app agent and the browser are held to the same rules.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.registry import SourceRegistryError

InputRequestKind = Literal["choose", "confirm", "connect", "free_text", "invite"]
NewInputRequestKind = Literal["choose", "confirm", "free_text", "invite"]
InputRequestStatus = Literal["pending", "answered", "dismissed"]
InputRequestChannel = Literal["in_app_agent", "api_key", "mcp", "session"]

#: Fail-loud bounds. A card is a question for a person, not a document
#: store; an oversized value is rejected with a reason, never cut short.
MAX_BODY_CHARS = 20_000
MAX_PAYLOAD_BYTES = 64 * 1024
MAX_OPTIONS = 50
MAX_FREE_TEXT_ANSWER_CHARS = 20_000


class InputRequestOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1, max_length=200)
    label: str = Field(min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=2000)


class InputRequestCreate(BaseModel):
    """What an agent asks. Connections are set up on the Connections page."""

    model_config = ConfigDict(extra="forbid")

    kind: NewInputRequestKind
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=MAX_BODY_CHARS)
    options: list[InputRequestOption] = Field(default_factory=list, max_length=MAX_OPTIONS)
    default_value: Optional[Any] = None
    payload: dict[str, Any] = Field(default_factory=dict)
    engagement_id: Optional[uuid.UUID] = None

    @model_validator(mode="after")
    def _check_kind_rules(self) -> "InputRequestCreate":
        self.title = self.title.strip()
        if not self.title:
            raise ValueError("title must not be blank")
        if self.kind == "choose":
            if len(self.options) < 2:
                raise ValueError("a choose card needs at least two options")
            values = [option.value for option in self.options]
            if len(set(values)) != len(values):
                raise ValueError("option values must be unique")
            if self.default_value is not None and self.default_value not in values:
                raise ValueError("default_value must be one of the option values")
        elif self.options:
            raise ValueError("options are only allowed on a choose card")
        if self.kind == "confirm" and not isinstance(self.default_value, (bool, type(None))):
            raise ValueError("a confirm card's default_value must be true or false")
        if self.kind == "free_text":
            if not isinstance(self.default_value, (str, type(None))):
                raise ValueError("a free_text card's default_value must be text")
            if len(self.default_value or "") > MAX_FREE_TEXT_ANSWER_CHARS:
                raise ValueError(
                    f"default_value is longer than {MAX_FREE_TEXT_ANSWER_CHARS} characters"
                )
        if self.kind == "invite" and self.default_value is not None:
            raise ValueError(
                "an invite card takes no default_value; put prefill in payload instead"
            )
        size = len(json.dumps(self.payload, default=str).encode("utf-8"))
        if size > MAX_PAYLOAD_BYTES:
            raise ValueError(
                f"payload is {size} bytes; the limit is {MAX_PAYLOAD_BYTES}. "
                "Link to the data instead of embedding it."
            )
        return self


class ConnectRequestCreate(InputRequestCreate):
    """A card with a Connect button. Only the agent inside Lodge posts one: it
    is beside the person when they press it. Outside agents share a link."""

    kind: Literal["connect"]  # type: ignore[assignment]
    connector_type: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _check_connector(self) -> "ConnectRequestCreate":
        if self.default_value is not None:
            raise ValueError("a connect card takes no default_value")
        try:
            SourceRegistry.get(self.connector_type)
        except SourceRegistryError:
            raise ValueError(
                f"{self.connector_type!r} is not a connector Lodge has; "
                "list the connector types to find the right one"
            ) from None
        return self


class InputRequestAnswer(BaseModel):
    """The person's answer. Its shape depends on the card's kind:
    choose -> an option value, confirm -> true/false, free_text -> text,
    invite -> {email, role}, connect -> {connected: true, connector_type, connector_id}."""

    model_config = ConfigDict(extra="forbid")

    answer: Any


class InputRequestRead(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    engagement_id: Optional[uuid.UUID]
    kind: InputRequestKind
    title: str
    body: str
    options: list[InputRequestOption]
    default_value: Optional[Any]
    connector_type: Optional[str]
    payload: dict[str, Any]
    status: InputRequestStatus
    answer: Optional[Any]
    requested_by_user_id: Optional[uuid.UUID]
    requested_via: InputRequestChannel
    conversation_id: Optional[uuid.UUID]
    answered_by_user_id: Optional[uuid.UUID]
    created_at: datetime
    answered_at: Optional[datetime]


__all__ = [
    "ConnectRequestCreate",
    "MAX_BODY_CHARS",
    "MAX_FREE_TEXT_ANSWER_CHARS",
    "MAX_OPTIONS",
    "MAX_PAYLOAD_BYTES",
    "InputRequestAnswer",
    "InputRequestChannel",
    "InputRequestCreate",
    "InputRequestKind",
    "InputRequestOption",
    "InputRequestRead",
    "InputRequestStatus",
]
