from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.catalog_relationship_type_properties_item import CatalogRelationshipTypePropertiesItem


T = TypeVar("T", bound="CatalogRelationshipType")


@_attrs_define
class CatalogRelationshipType:
    """
    Attributes:
        cardinality (str):
        deprecated (bool):
        description (None | str):
        display_name (str):
        from_entity_type (str):
        id (UUID):
        name (str):
        properties (list[CatalogRelationshipTypePropertiesItem]): The type's property definitions.
        to_entity_type (str):
    """

    cardinality: str
    deprecated: bool
    description: None | str
    display_name: str
    from_entity_type: str
    id: UUID
    name: str
    properties: list[CatalogRelationshipTypePropertiesItem]
    to_entity_type: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        cardinality = self.cardinality

        deprecated = self.deprecated

        description: None | str
        description = self.description

        display_name = self.display_name

        from_entity_type = self.from_entity_type

        id = str(self.id)

        name = self.name

        properties = []
        for properties_item_data in self.properties:
            properties_item = properties_item_data.to_dict()
            properties.append(properties_item)

        to_entity_type = self.to_entity_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "cardinality": cardinality,
                "deprecated": deprecated,
                "description": description,
                "display_name": display_name,
                "from_entity_type": from_entity_type,
                "id": id,
                "name": name,
                "properties": properties,
                "to_entity_type": to_entity_type,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.catalog_relationship_type_properties_item import CatalogRelationshipTypePropertiesItem  # noqa: PLC0415

        d = dict(src_dict)
        cardinality = d.pop("cardinality")

        deprecated = d.pop("deprecated")

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        display_name = d.pop("display_name")

        from_entity_type = d.pop("from_entity_type")

        id = UUID(d.pop("id"))

        name = d.pop("name")

        properties = []
        _properties = d.pop("properties")
        for properties_item_data in _properties:
            properties_item = CatalogRelationshipTypePropertiesItem.from_dict(properties_item_data)

            properties.append(properties_item)

        to_entity_type = d.pop("to_entity_type")

        catalog_relationship_type = cls(
            cardinality=cardinality,
            deprecated=deprecated,
            description=description,
            display_name=display_name,
            from_entity_type=from_entity_type,
            id=id,
            name=name,
            properties=properties,
            to_entity_type=to_entity_type,
        )

        catalog_relationship_type.additional_properties = d
        return catalog_relationship_type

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
