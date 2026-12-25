from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="WorkflowAgentTaskCreate")


@_attrs_define
class WorkflowAgentTaskCreate:
    """
    Attributes:
        goal_prompt (str):
        name (str):
        project_id (UUID):
        description (None | str | Unset):
        stop_condition (None | str | Unset):
    """

    goal_prompt: str
    name: str
    project_id: UUID
    description: None | str | Unset = UNSET
    stop_condition: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        goal_prompt = self.goal_prompt

        name = self.name

        project_id = str(self.project_id)

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        stop_condition: None | str | Unset
        if isinstance(self.stop_condition, Unset):
            stop_condition = UNSET
        else:
            stop_condition = self.stop_condition

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "goal_prompt": goal_prompt,
                "name": name,
                "project_id": project_id,
            }
        )
        if description is not UNSET:
            field_dict["description"] = description
        if stop_condition is not UNSET:
            field_dict["stop_condition"] = stop_condition

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        goal_prompt = d.pop("goal_prompt")

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_stop_condition(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        stop_condition = _parse_stop_condition(d.pop("stop_condition", UNSET))

        workflow_agent_task_create = cls(
            goal_prompt=goal_prompt,
            name=name,
            project_id=project_id,
            description=description,
            stop_condition=stop_condition,
        )

        workflow_agent_task_create.additional_properties = d
        return workflow_agent_task_create

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
