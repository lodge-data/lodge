from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ManagedPipelineDependencySpec")


@_attrs_define
class ManagedPipelineDependencySpec:
    """
    Attributes:
        node_key (str):
        include_upstream (bool | Unset):  Default: False.
        on_failure (str | Unset):  Default: 'stop_downstream'.
        required (bool | Unset):  Default: True.
    """

    node_key: str
    include_upstream: bool | Unset = False
    on_failure: str | Unset = "stop_downstream"
    required: bool | Unset = True
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        node_key = self.node_key

        include_upstream = self.include_upstream

        on_failure = self.on_failure

        required = self.required

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "node_key": node_key,
            }
        )
        if include_upstream is not UNSET:
            field_dict["include_upstream"] = include_upstream
        if on_failure is not UNSET:
            field_dict["on_failure"] = on_failure
        if required is not UNSET:
            field_dict["required"] = required

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        node_key = d.pop("node_key")

        include_upstream = d.pop("include_upstream", UNSET)

        on_failure = d.pop("on_failure", UNSET)

        required = d.pop("required", UNSET)

        managed_pipeline_dependency_spec = cls(
            node_key=node_key,
            include_upstream=include_upstream,
            on_failure=on_failure,
            required=required,
        )

        managed_pipeline_dependency_spec.additional_properties = d
        return managed_pipeline_dependency_spec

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
