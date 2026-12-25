from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="DependencyEdge")


@_attrs_define
class DependencyEdge:
    """
    Attributes:
        from_entity_id (UUID):
        id (UUID):
        relationship_type (str):
        to_entity_id (UUID):
    """

    from_entity_id: UUID
    id: UUID
    relationship_type: str
    to_entity_id: UUID
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from_entity_id = str(self.from_entity_id)

        id = str(self.id)

        relationship_type = self.relationship_type

        to_entity_id = str(self.to_entity_id)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "from_entity_id": from_entity_id,
                "id": id,
                "relationship_type": relationship_type,
                "to_entity_id": to_entity_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        from_entity_id = UUID(d.pop("from_entity_id"))

        id = UUID(d.pop("id"))

        relationship_type = d.pop("relationship_type")

        to_entity_id = UUID(d.pop("to_entity_id"))

        dependency_edge = cls(
            from_entity_id=from_entity_id,
            id=id,
            relationship_type=relationship_type,
            to_entity_id=to_entity_id,
        )

        dependency_edge.additional_properties = d
        return dependency_edge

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
