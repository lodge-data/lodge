"""Contracts for the App Workspace capability broker."""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

MAX_APP_CAPABILITY_ARGUMENT_BYTES = 256 * 1024


class AppCapabilityRequest(BaseModel):
    action: Literal["capabilities", "describe", "call"]
    name: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        pattern=r"^[a-z][a-z0-9_]*$",
    )
    arguments: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_action_fields(self) -> "AppCapabilityRequest":
        if self.action in {"describe", "call"} and self.name is None:
            raise ValueError(f"{self.action} requires a capability name")
        if self.action == "capabilities" and (self.name is not None or self.arguments):
            raise ValueError("capabilities does not accept a name or arguments")
        if self.action == "describe" and self.arguments:
            raise ValueError("describe does not accept arguments")
        encoded = json.dumps(self.arguments, separators=(",", ":"), default=str).encode()
        if len(encoded) > MAX_APP_CAPABILITY_ARGUMENT_BYTES:
            raise ValueError(
                f"capability arguments exceed {MAX_APP_CAPABILITY_ARGUMENT_BYTES} bytes"
            )
        return self


__all__ = ["AppCapabilityRequest", "MAX_APP_CAPABILITY_ARGUMENT_BYTES"]
