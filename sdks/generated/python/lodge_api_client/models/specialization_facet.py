from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="SpecializationFacet")


@_attrs_define
class SpecializationFacet:
    """
    Attributes:
        canonical_name (str):
        depth (int):
        entity_id (UUID):
        entity_type (str):
        group_key (str):
        group_label (str):
        mention_count (int):
        parent_entity_id (UUID):
        relationship_id (UUID):
        relationship_type (str):
    """

    canonical_name: str
    depth: int
    entity_id: UUID
    entity_type: str
    group_key: str
    group_label: str
    mention_count: int
    parent_entity_id: UUID
    relationship_id: UUID
    relationship_type: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        canonical_name = self.canonical_name

        depth = self.depth

        entity_id = str(self.entity_id)

        entity_type = self.entity_type

        group_key = self.group_key

        group_label = self.group_label

        mention_count = self.mention_count

        parent_entity_id = str(self.parent_entity_id)

        relationship_id = str(self.relationship_id)

        relationship_type = self.relationship_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "canonical_name": canonical_name,
                "depth": depth,
                "entity_id": entity_id,
                "entity_type": entity_type,
                "group_key": group_key,
                "group_label": group_label,
                "mention_count": mention_count,
                "parent_entity_id": parent_entity_id,
                "relationship_id": relationship_id,
                "relationship_type": relationship_type,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        canonical_name = d.pop("canonical_name")

        depth = d.pop("depth")

        entity_id = UUID(d.pop("entity_id"))

        entity_type = d.pop("entity_type")

        group_key = d.pop("group_key")

        group_label = d.pop("group_label")

        mention_count = d.pop("mention_count")

        parent_entity_id = UUID(d.pop("parent_entity_id"))

        relationship_id = UUID(d.pop("relationship_id"))

        relationship_type = d.pop("relationship_type")

        specialization_facet = cls(
            canonical_name=canonical_name,
            depth=depth,
            entity_id=entity_id,
            entity_type=entity_type,
            group_key=group_key,
            group_label=group_label,
            mention_count=mention_count,
            parent_entity_id=parent_entity_id,
            relationship_id=relationship_id,
            relationship_type=relationship_type,
        )

        specialization_facet.additional_properties = d
        return specialization_facet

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
