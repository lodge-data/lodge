from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="TemplateContents")


@_attrs_define
class TemplateContents:
    """Names of what an install creates besides the app and the types.

    Attributes:
        agent_tasks (list[str]):
        connectors (list[str]):
        functions (list[str]):
        operation_types (list[str]):
        pipelines (list[str]):
        rules (list[str]):
    """

    agent_tasks: list[str]
    connectors: list[str]
    functions: list[str]
    operation_types: list[str]
    pipelines: list[str]
    rules: list[str]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        agent_tasks = self.agent_tasks

        connectors = self.connectors

        functions = self.functions

        operation_types = self.operation_types

        pipelines = self.pipelines

        rules = self.rules

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "agent_tasks": agent_tasks,
                "connectors": connectors,
                "functions": functions,
                "operation_types": operation_types,
                "pipelines": pipelines,
                "rules": rules,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        agent_tasks = cast(list[str], d.pop("agent_tasks"))

        connectors = cast(list[str], d.pop("connectors"))

        functions = cast(list[str], d.pop("functions"))

        operation_types = cast(list[str], d.pop("operation_types"))

        pipelines = cast(list[str], d.pop("pipelines"))

        rules = cast(list[str], d.pop("rules"))

        template_contents = cls(
            agent_tasks=agent_tasks,
            connectors=connectors,
            functions=functions,
            operation_types=operation_types,
            pipelines=pipelines,
            rules=rules,
        )

        template_contents.additional_properties = d
        return template_contents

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
