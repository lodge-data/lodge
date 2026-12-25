from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="EntityWriteHintMatch")


@_attrs_define
class EntityWriteHintMatch:
    """
    Attributes:
        canonical_name (str):
        entity_id (UUID):
        entity_type (str):
    """

    canonical_name: str
    entity_id: UUID
    entity_type: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        canonical_name = self.canonical_name

        entity_id = str(self.entity_id)

        entity_type = self.entity_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "canonical_name": canonical_name,
                "entity_id": entity_id,
                "entity_type": entity_type,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        canonical_name = d.pop("canonical_name")

        entity_id = UUID(d.pop("entity_id"))

        entity_type = d.pop("entity_type")

        entity_write_hint_match = cls(
            canonical_name=canonical_name,
            entity_id=entity_id,
            entity_type=entity_type,
        )

        entity_write_hint_match.additional_properties = d
        return entity_write_hint_match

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
