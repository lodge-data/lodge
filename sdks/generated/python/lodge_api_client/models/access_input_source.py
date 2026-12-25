from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AccessInputSource")


@_attrs_define
class AccessInputSource:
    """An active mapping that writes a relationship a grant follows.

    Attributes:
        mapping_id (UUID):
        materialization_id (None | UUID): The newest certified revision of its table, when it has one.
        name (str):
        relationship_types (list[str]):
    """

    mapping_id: UUID
    materialization_id: None | UUID
    name: str
    relationship_types: list[str]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        mapping_id = str(self.mapping_id)

        materialization_id: None | str
        if isinstance(self.materialization_id, UUID):
            materialization_id = str(self.materialization_id)
        else:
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
        mapping_id = UUID(d.pop("mapping_id"))

        def _parse_materialization_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                materialization_id_type_0 = UUID(data)

                return materialization_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        materialization_id = _parse_materialization_id(d.pop("materialization_id"))

        name = d.pop("name")

        relationship_types = cast(list[str], d.pop("relationship_types"))

        access_input_source = cls(
            mapping_id=mapping_id,
            materialization_id=materialization_id,
            name=name,
            relationship_types=relationship_types,
        )

        access_input_source.additional_properties = d
        return access_input_source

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
