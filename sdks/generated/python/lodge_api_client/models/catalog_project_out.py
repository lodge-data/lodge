from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.catalog_entity_type import CatalogEntityType
    from ..models.catalog_relationship_type import CatalogRelationshipType


T = TypeVar("T", bound="CatalogProjectOut")


@_attrs_define
class CatalogProjectOut:
    """
    Attributes:
        entity_types (list[CatalogEntityType]):
        project_id (UUID):
        project_name (str):
        relationship_types (list[CatalogRelationshipType]):
    """

    entity_types: list[CatalogEntityType]
    project_id: UUID
    project_name: str
    relationship_types: list[CatalogRelationshipType]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_types = []
        for entity_types_item_data in self.entity_types:
            entity_types_item = entity_types_item_data.to_dict()
            entity_types.append(entity_types_item)

        project_id = str(self.project_id)

        project_name = self.project_name

        relationship_types = []
        for relationship_types_item_data in self.relationship_types:
            relationship_types_item = relationship_types_item_data.to_dict()
            relationship_types.append(relationship_types_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_types": entity_types,
                "project_id": project_id,
                "project_name": project_name,
                "relationship_types": relationship_types,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.catalog_entity_type import CatalogEntityType  # noqa: PLC0415
        from ..models.catalog_relationship_type import CatalogRelationshipType  # noqa: PLC0415

        d = dict(src_dict)
        entity_types = []
        _entity_types = d.pop("entity_types")
        for entity_types_item_data in _entity_types:
            entity_types_item = CatalogEntityType.from_dict(entity_types_item_data)

            entity_types.append(entity_types_item)

        project_id = UUID(d.pop("project_id"))

        project_name = d.pop("project_name")

        relationship_types = []
        _relationship_types = d.pop("relationship_types")
        for relationship_types_item_data in _relationship_types:
            relationship_types_item = CatalogRelationshipType.from_dict(relationship_types_item_data)

            relationship_types.append(relationship_types_item)

        catalog_project_out = cls(
            entity_types=entity_types,
            project_id=project_id,
            project_name=project_name,
            relationship_types=relationship_types,
        )

        catalog_project_out.additional_properties = d
        return catalog_project_out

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
