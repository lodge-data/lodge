from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="OperationalRuleCreateParameterBindings")


@_attrs_define
class OperationalRuleCreateParameterBindings:
    """Each operation parameter is a scalar literal or exactly one of {'literal': value}, {'property': 'name'}, {'event':
    'name'}, {'record': 'id' or 'name'} for the object itself, or {'linked': {'relationship': 'name', 'property':
    'name'}} for the object linked last by that relationship; 'direction': 'in' follows it backwards, and 'record' in
    place of 'property' takes the linked object's ID or name.

    """

    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        operational_rule_create_parameter_bindings = cls()

        operational_rule_create_parameter_bindings.additional_properties = d
        return operational_rule_create_parameter_bindings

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
