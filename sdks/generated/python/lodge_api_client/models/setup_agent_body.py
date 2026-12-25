from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define

from ..models.setup_agent_body_agent_choice import SetupAgentBodyAgentChoice

T = TypeVar("T", bound="SetupAgentBody")


@_attrs_define
class SetupAgentBody:
    """
    Attributes:
        agent_choice (SetupAgentBodyAgentChoice):
    """

    agent_choice: SetupAgentBodyAgentChoice

    def to_dict(self) -> dict[str, Any]:
        agent_choice = self.agent_choice.value

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "agent_choice": agent_choice,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        agent_choice = SetupAgentBodyAgentChoice(d.pop("agent_choice"))

        setup_agent_body = cls(
            agent_choice=agent_choice,
        )

        return setup_agent_body
