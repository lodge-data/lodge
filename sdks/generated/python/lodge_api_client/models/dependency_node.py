from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="DependencyNode")


@_attrs_define
class DependencyNode:
    """
    Attributes:
        entity_type (str):
        id (UUID):
        project_id (UUID): Project that owns the entity. It differs from the requested project for an entity at the far
            end of a cross-project link, which is read on its owner's Main.
    """

    entity_type: str
    id: UUID
    project_id: UUID
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_type = self.entity_type

        id = str(self.id)

        project_id = str(self.project_id)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_type": entity_type,
                "id": id,
                "project_id": project_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        entity_type = d.pop("entity_type")

        id = UUID(d.pop("id"))

        project_id = UUID(d.pop("project_id"))

        dependency_node = cls(
            entity_type=entity_type,
            id=id,
            project_id=project_id,
        )

        dependency_node.additional_properties = d
        return dependency_node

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
