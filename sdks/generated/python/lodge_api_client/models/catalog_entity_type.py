from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.catalog_entity_type_properties_item import CatalogEntityTypePropertiesItem


T = TypeVar("T", bound="CatalogEntityType")


@_attrs_define
class CatalogEntityType:
    """
    Attributes:
        deprecated (bool):
        description (None | str):
        display_name (str):
        entity_count (int | None): Live entities of this type the caller can read, merged members and archived entities
            excluded. Null when the caller may list the project's types but not read its entities.
        id (UUID):
        name (str):
        parent_type (None | str):
        properties (list[CatalogEntityTypePropertiesItem]): The type's property definitions.
        stratum (str):
    """

    deprecated: bool
    description: None | str
    display_name: str
    entity_count: int | None
    id: UUID
    name: str
    parent_type: None | str
    properties: list[CatalogEntityTypePropertiesItem]
    stratum: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        deprecated = self.deprecated

        description: None | str
        description = self.description

        display_name = self.display_name

        entity_count: int | None
        entity_count = self.entity_count

        id = str(self.id)

        name = self.name

        parent_type: None | str
        parent_type = self.parent_type

        properties = []
        for properties_item_data in self.properties:
            properties_item = properties_item_data.to_dict()
            properties.append(properties_item)

        stratum = self.stratum

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "deprecated": deprecated,
                "description": description,
                "display_name": display_name,
                "entity_count": entity_count,
                "id": id,
                "name": name,
                "parent_type": parent_type,
                "properties": properties,
                "stratum": stratum,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.catalog_entity_type_properties_item import CatalogEntityTypePropertiesItem  # noqa: PLC0415

        d = dict(src_dict)
        deprecated = d.pop("deprecated")

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        display_name = d.pop("display_name")

        def _parse_entity_count(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        entity_count = _parse_entity_count(d.pop("entity_count"))

        id = UUID(d.pop("id"))

        name = d.pop("name")

        def _parse_parent_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        parent_type = _parse_parent_type(d.pop("parent_type"))

        properties = []
        _properties = d.pop("properties")
        for properties_item_data in _properties:
            properties_item = CatalogEntityTypePropertiesItem.from_dict(properties_item_data)

            properties.append(properties_item)

        stratum = d.pop("stratum")

        catalog_entity_type = cls(
            deprecated=deprecated,
            description=description,
            display_name=display_name,
            entity_count=entity_count,
            id=id,
            name=name,
            parent_type=parent_type,
            properties=properties,
            stratum=stratum,
        )

        catalog_entity_type.additional_properties = d
        return catalog_entity_type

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
