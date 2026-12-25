from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="NewRelationshipSocket")


@_attrs_define
class NewRelationshipSocket:
    """
    Attributes:
        description (None | str):
        display_name (str):
        from_entity_type (str):
        name (str):
        resolved_from (None | str): Your type at the from end when that end is already bound, else the suggestion.
        resolved_to (None | str):
        suggestion (None | str):
        to_entity_type (str):
    """

    description: None | str
    display_name: str
    from_entity_type: str
    name: str
    resolved_from: None | str
    resolved_to: None | str
    suggestion: None | str
    to_entity_type: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        description: None | str
        description = self.description

        display_name = self.display_name

        from_entity_type = self.from_entity_type

        name = self.name

        resolved_from: None | str
        resolved_from = self.resolved_from

        resolved_to: None | str
        resolved_to = self.resolved_to

        suggestion: None | str
        suggestion = self.suggestion

        to_entity_type = self.to_entity_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "description": description,
                "display_name": display_name,
                "from_entity_type": from_entity_type,
                "name": name,
                "resolved_from": resolved_from,
                "resolved_to": resolved_to,
                "suggestion": suggestion,
                "to_entity_type": to_entity_type,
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

        from_entity_type = d.pop("from_entity_type")

        name = d.pop("name")

        def _parse_resolved_from(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        resolved_from = _parse_resolved_from(d.pop("resolved_from"))

        def _parse_resolved_to(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        resolved_to = _parse_resolved_to(d.pop("resolved_to"))

        def _parse_suggestion(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        suggestion = _parse_suggestion(d.pop("suggestion"))

        to_entity_type = d.pop("to_entity_type")

        new_relationship_socket = cls(
            description=description,
            display_name=display_name,
            from_entity_type=from_entity_type,
            name=name,
            resolved_from=resolved_from,
            resolved_to=resolved_to,
            suggestion=suggestion,
            to_entity_type=to_entity_type,
        )

        new_relationship_socket.additional_properties = d
        return new_relationship_socket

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
