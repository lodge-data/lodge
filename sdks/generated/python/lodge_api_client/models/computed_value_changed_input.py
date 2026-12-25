from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.computed_value_changed_input_change import ComputedValueChangedInputChange

T = TypeVar("T", bound="ComputedValueChangedInput")


@_attrs_define
class ComputedValueChangedInput:
    """An input that changed after the run read it.

    The id, name and type are null when the input is gone or the caller may not
    read it.

        Attributes:
            change (ComputedValueChangedInputChange):
            changed_at (datetime.datetime | None):
            entity_id (None | UUID):
            entity_name (None | str):
            entity_type (None | str):
            properties (list[str]):
            restricted_property_count (int): Changed properties the caller may not read, counted and not named.
    """

    change: ComputedValueChangedInputChange
    changed_at: datetime.datetime | None
    entity_id: None | UUID
    entity_name: None | str
    entity_type: None | str
    properties: list[str]
    restricted_property_count: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        change = self.change.value

        changed_at: None | str
        if isinstance(self.changed_at, datetime.datetime):
            changed_at = self.changed_at.isoformat()
        else:
            changed_at = self.changed_at

        entity_id: None | str
        if isinstance(self.entity_id, UUID):
            entity_id = str(self.entity_id)
        else:
            entity_id = self.entity_id

        entity_name: None | str
        entity_name = self.entity_name

        entity_type: None | str
        entity_type = self.entity_type

        properties = self.properties

        restricted_property_count = self.restricted_property_count

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "change": change,
                "changed_at": changed_at,
                "entity_id": entity_id,
                "entity_name": entity_name,
                "entity_type": entity_type,
                "properties": properties,
                "restricted_property_count": restricted_property_count,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        change = ComputedValueChangedInputChange(d.pop("change"))

        def _parse_changed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                changed_at_type_0 = datetime.datetime.fromisoformat(data)

                return changed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        changed_at = _parse_changed_at(d.pop("changed_at"))

        def _parse_entity_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                entity_id_type_0 = UUID(data)

                return entity_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        entity_id = _parse_entity_id(d.pop("entity_id"))

        def _parse_entity_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        entity_name = _parse_entity_name(d.pop("entity_name"))

        def _parse_entity_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        entity_type = _parse_entity_type(d.pop("entity_type"))

        properties = cast(list[str], d.pop("properties"))

        restricted_property_count = d.pop("restricted_property_count")

        computed_value_changed_input = cls(
            change=change,
            changed_at=changed_at,
            entity_id=entity_id,
            entity_name=entity_name,
            entity_type=entity_type,
            properties=properties,
            restricted_property_count=restricted_property_count,
        )

        computed_value_changed_input.additional_properties = d
        return computed_value_changed_input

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
