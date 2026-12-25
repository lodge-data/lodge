from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="MappingRetireBody")


@_attrs_define
class MappingRetireBody:
    """Retire an active mapping; its outputs stay until a purge run removes them.

    Attributes:
        confirm_mapping_name (str):
    """

    confirm_mapping_name: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        confirm_mapping_name = self.confirm_mapping_name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "confirm_mapping_name": confirm_mapping_name,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        confirm_mapping_name = d.pop("confirm_mapping_name")

        mapping_retire_body = cls(
            confirm_mapping_name=confirm_mapping_name,
        )

        mapping_retire_body.additional_properties = d
        return mapping_retire_body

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
