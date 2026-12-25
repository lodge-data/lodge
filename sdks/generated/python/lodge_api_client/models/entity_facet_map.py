from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.specialization_facet_group import SpecializationFacetGroup


T = TypeVar("T", bound="EntityFacetMap")


@_attrs_define
class EntityFacetMap:
    """Specializations reachable from the entity, grouped for navigation.

    Attributes:
        groups (list[SpecializationFacetGroup]):
        max_depth (int):
        relationship_type (str):
        root_entity_id (UUID):
        schema (str): "lodge.ontology.entity_facet_map.v1".
        total_facets (int):
        truncated (bool):
    """

    groups: list[SpecializationFacetGroup]
    max_depth: int
    relationship_type: str
    root_entity_id: UUID
    schema: str
    total_facets: int
    truncated: bool
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        groups = []
        for groups_item_data in self.groups:
            groups_item = groups_item_data.to_dict()
            groups.append(groups_item)

        max_depth = self.max_depth

        relationship_type = self.relationship_type

        root_entity_id = str(self.root_entity_id)

        schema = self.schema

        total_facets = self.total_facets

        truncated = self.truncated

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "groups": groups,
                "max_depth": max_depth,
                "relationship_type": relationship_type,
                "root_entity_id": root_entity_id,
                "schema": schema,
                "total_facets": total_facets,
                "truncated": truncated,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.specialization_facet_group import SpecializationFacetGroup  # noqa: PLC0415

        d = dict(src_dict)
        groups = []
        _groups = d.pop("groups")
        for groups_item_data in _groups:
            groups_item = SpecializationFacetGroup.from_dict(groups_item_data)

            groups.append(groups_item)

        max_depth = d.pop("max_depth")

        relationship_type = d.pop("relationship_type")

        root_entity_id = UUID(d.pop("root_entity_id"))

        schema = d.pop("schema")

        total_facets = d.pop("total_facets")

        truncated = d.pop("truncated")

        entity_facet_map = cls(
            groups=groups,
            max_depth=max_depth,
            relationship_type=relationship_type,
            root_entity_id=root_entity_id,
            schema=schema,
            total_facets=total_facets,
            truncated=truncated,
        )

        entity_facet_map.additional_properties = d
        return entity_facet_map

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
