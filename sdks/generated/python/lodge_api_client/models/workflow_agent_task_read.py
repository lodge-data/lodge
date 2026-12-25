from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.workflow_agent_task_read_input_schema_item import WorkflowAgentTaskReadInputSchemaItem
    from ..models.workflow_agent_task_read_output_contract import WorkflowAgentTaskReadOutputContract
    from ..models.workflow_agent_task_read_tool_policy import WorkflowAgentTaskReadToolPolicy


T = TypeVar("T", bound="WorkflowAgentTaskRead")


@_attrs_define
class WorkflowAgentTaskRead:
    """A reusable agent task as every agent-task route returns it.

    Attributes:
        description (None | str):
        goal_prompt (str):
        id (UUID):
        input_schema (list[WorkflowAgentTaskReadInputSchemaItem]):
        name (str):
        output_contract (WorkflowAgentTaskReadOutputContract):
        project_id (UUID):
        stop_condition (None | str):
        tool_policy (WorkflowAgentTaskReadToolPolicy):
    """

    description: None | str
    goal_prompt: str
    id: UUID
    input_schema: list[WorkflowAgentTaskReadInputSchemaItem]
    name: str
    output_contract: WorkflowAgentTaskReadOutputContract
    project_id: UUID
    stop_condition: None | str
    tool_policy: WorkflowAgentTaskReadToolPolicy
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        description: None | str
        description = self.description

        goal_prompt = self.goal_prompt

        id = str(self.id)

        input_schema = []
        for input_schema_item_data in self.input_schema:
            input_schema_item = input_schema_item_data.to_dict()
            input_schema.append(input_schema_item)

        name = self.name

        output_contract = self.output_contract.to_dict()

        project_id = str(self.project_id)

        stop_condition: None | str
        stop_condition = self.stop_condition

        tool_policy = self.tool_policy.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "description": description,
                "goal_prompt": goal_prompt,
                "id": id,
                "input_schema": input_schema,
                "name": name,
                "output_contract": output_contract,
                "project_id": project_id,
                "stop_condition": stop_condition,
                "tool_policy": tool_policy,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.workflow_agent_task_read_input_schema_item import WorkflowAgentTaskReadInputSchemaItem  # noqa: PLC0415
        from ..models.workflow_agent_task_read_output_contract import WorkflowAgentTaskReadOutputContract  # noqa: PLC0415
        from ..models.workflow_agent_task_read_tool_policy import WorkflowAgentTaskReadToolPolicy  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        goal_prompt = d.pop("goal_prompt")

        id = UUID(d.pop("id"))

        input_schema = []
        _input_schema = d.pop("input_schema")
        for input_schema_item_data in _input_schema:
            input_schema_item = WorkflowAgentTaskReadInputSchemaItem.from_dict(input_schema_item_data)

            input_schema.append(input_schema_item)

        name = d.pop("name")

        output_contract = WorkflowAgentTaskReadOutputContract.from_dict(d.pop("output_contract"))

        project_id = UUID(d.pop("project_id"))

        def _parse_stop_condition(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        stop_condition = _parse_stop_condition(d.pop("stop_condition"))

        tool_policy = WorkflowAgentTaskReadToolPolicy.from_dict(d.pop("tool_policy"))

        workflow_agent_task_read = cls(
            description=description,
            goal_prompt=goal_prompt,
            id=id,
            input_schema=input_schema,
            name=name,
            output_contract=output_contract,
            project_id=project_id,
            stop_condition=stop_condition,
            tool_policy=tool_policy,
        )

        workflow_agent_task_read.additional_properties = d
        return workflow_agent_task_read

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
