from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="EntityTypeCreateTimeBinding")


@_attrs_define
class EntityTypeCreateTimeBinding:
    """When entities of this type are valid. {} means timeless. Otherwise {'valid_from_property': str, 'valid_to_property':
    str}, either key optional, each naming one of the type's own 'date' or 'string' properties holding ISO 8601 values.
    The window is derived onto every entity at property sync and drives the map replay clock and as-of reads.

    """

    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        entity_type_create_time_binding = cls()

        entity_type_create_time_binding.additional_properties = d
        return entity_type_create_time_binding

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
