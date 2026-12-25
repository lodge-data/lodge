from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AccessChangeInputSource")


@_attrs_define
class AccessChangeInputSource:
    """
    Attributes:
        mapping_id (str):
        materialization_id (None | str):
        name (str):
        relationship_types (list[str]):
    """

    mapping_id: str
    materialization_id: None | str
    name: str
    relationship_types: list[str]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        mapping_id = self.mapping_id

        materialization_id: None | str
        materialization_id = self.materialization_id

        name = self.name

        relationship_types = self.relationship_types

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "mapping_id": mapping_id,
                "materialization_id": materialization_id,
                "name": name,
                "relationship_types": relationship_types,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        mapping_id = d.pop("mapping_id")

        def _parse_materialization_id(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        materialization_id = _parse_materialization_id(d.pop("materialization_id"))

        name = d.pop("name")

        relationship_types = cast(list[str], d.pop("relationship_types"))

        access_change_input_source = cls(
            mapping_id=mapping_id,
            materialization_id=materialization_id,
            name=name,
            relationship_types=relationship_types,
        )

        access_change_input_source.additional_properties = d
        return access_change_input_source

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
