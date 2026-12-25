from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.workflow_agent_task_update_output_contract_type_0 import WorkflowAgentTaskUpdateOutputContractType0
    from ..models.workflow_agent_task_update_tool_policy_type_0 import WorkflowAgentTaskUpdateToolPolicyType0


T = TypeVar("T", bound="WorkflowAgentTaskUpdate")


@_attrs_define
class WorkflowAgentTaskUpdate:
    """Operator edits to a reusable agent task's instructions and contract.

    Attributes:
        description (None | str | Unset):
        goal_prompt (None | str | Unset):
        output_contract (None | Unset | WorkflowAgentTaskUpdateOutputContractType0):
        stop_condition (None | str | Unset):
        tool_policy (None | Unset | WorkflowAgentTaskUpdateToolPolicyType0):
    """

    description: None | str | Unset = UNSET
    goal_prompt: None | str | Unset = UNSET
    output_contract: None | Unset | WorkflowAgentTaskUpdateOutputContractType0 = UNSET
    stop_condition: None | str | Unset = UNSET
    tool_policy: None | Unset | WorkflowAgentTaskUpdateToolPolicyType0 = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.workflow_agent_task_update_output_contract_type_0 import (
            WorkflowAgentTaskUpdateOutputContractType0,  # noqa: PLC0415
        )
        from ..models.workflow_agent_task_update_tool_policy_type_0 import WorkflowAgentTaskUpdateToolPolicyType0  # noqa: PLC0415

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        goal_prompt: None | str | Unset
        if isinstance(self.goal_prompt, Unset):
            goal_prompt = UNSET
        else:
            goal_prompt = self.goal_prompt

        output_contract: dict[str, Any] | None | Unset
        if isinstance(self.output_contract, Unset):
            output_contract = UNSET
        elif isinstance(self.output_contract, WorkflowAgentTaskUpdateOutputContractType0):
            output_contract = self.output_contract.to_dict()
        else:
            output_contract = self.output_contract

        stop_condition: None | str | Unset
        if isinstance(self.stop_condition, Unset):
            stop_condition = UNSET
        else:
            stop_condition = self.stop_condition

        tool_policy: dict[str, Any] | None | Unset
        if isinstance(self.tool_policy, Unset):
            tool_policy = UNSET
        elif isinstance(self.tool_policy, WorkflowAgentTaskUpdateToolPolicyType0):
            tool_policy = self.tool_policy.to_dict()
        else:
            tool_policy = self.tool_policy

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if description is not UNSET:
            field_dict["description"] = description
        if goal_prompt is not UNSET:
            field_dict["goal_prompt"] = goal_prompt
        if output_contract is not UNSET:
            field_dict["output_contract"] = output_contract
        if stop_condition is not UNSET:
            field_dict["stop_condition"] = stop_condition
        if tool_policy is not UNSET:
            field_dict["tool_policy"] = tool_policy

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.workflow_agent_task_update_output_contract_type_0 import (
            WorkflowAgentTaskUpdateOutputContractType0,  # noqa: PLC0415
        )
        from ..models.workflow_agent_task_update_tool_policy_type_0 import WorkflowAgentTaskUpdateToolPolicyType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_goal_prompt(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        goal_prompt = _parse_goal_prompt(d.pop("goal_prompt", UNSET))

        def _parse_output_contract(data: object) -> None | Unset | WorkflowAgentTaskUpdateOutputContractType0:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                output_contract_type_0 = WorkflowAgentTaskUpdateOutputContractType0.from_dict(data)

                return output_contract_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | WorkflowAgentTaskUpdateOutputContractType0, data)

        output_contract = _parse_output_contract(d.pop("output_contract", UNSET))

        def _parse_stop_condition(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        stop_condition = _parse_stop_condition(d.pop("stop_condition", UNSET))

        def _parse_tool_policy(data: object) -> None | Unset | WorkflowAgentTaskUpdateToolPolicyType0:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                tool_policy_type_0 = WorkflowAgentTaskUpdateToolPolicyType0.from_dict(data)

                return tool_policy_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | WorkflowAgentTaskUpdateToolPolicyType0, data)

        tool_policy = _parse_tool_policy(d.pop("tool_policy", UNSET))

        workflow_agent_task_update = cls(
            description=description,
            goal_prompt=goal_prompt,
            output_contract=output_contract,
            stop_condition=stop_condition,
            tool_policy=tool_policy,
        )

        workflow_agent_task_update.additional_properties = d
        return workflow_agent_task_update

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
