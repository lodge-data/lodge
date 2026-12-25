from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="EntityTypeSocket")


@_attrs_define
class EntityTypeSocket:
    """
    Attributes:
        description (None | str):
        display_name (str):
        name (str):
        properties (list[str]): Declared properties, inherited ones included.
        states (list[str]):
        stratum (str):
        suggestion (None | str): The target type this socket binds to by default, or null to add or skip.
    """

    description: None | str
    display_name: str
    name: str
    properties: list[str]
    states: list[str]
    stratum: str
    suggestion: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        description: None | str
        description = self.description

        display_name = self.display_name

        name = self.name

        properties = self.properties

        states = self.states

        stratum = self.stratum

        suggestion: None | str
        suggestion = self.suggestion

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "description": description,
                "display_name": display_name,
                "name": name,
                "properties": properties,
                "states": states,
                "stratum": stratum,
                "suggestion": suggestion,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        display_name = d.pop("display_name")

        name = d.pop("name")

        properties = cast(list[str], d.pop("properties"))

        states = cast(list[str], d.pop("states"))

        stratum = d.pop("stratum")

        def _parse_suggestion(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        suggestion = _parse_suggestion(d.pop("suggestion"))

        entity_type_socket = cls(
            description=description,
            display_name=display_name,
            name=name,
            properties=properties,
            states=states,
            stratum=stratum,
            suggestion=suggestion,
        )

        entity_type_socket.additional_properties = d
        return entity_type_socket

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
