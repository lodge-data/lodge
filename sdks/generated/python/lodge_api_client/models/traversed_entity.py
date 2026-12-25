from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="TraversedEntity")


@_attrs_define
class TraversedEntity:
    """
    Attributes:
        canonical_name (None | str):
        entity_type (None | str):
        id (UUID):
        depth (int | Unset):  Default: 0.
    """

    canonical_name: None | str
    entity_type: None | str
    id: UUID
    depth: int | Unset = 0
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        canonical_name: None | str
        canonical_name = self.canonical_name

        entity_type: None | str
        entity_type = self.entity_type

        id = str(self.id)

        depth = self.depth

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "canonical_name": canonical_name,
                "entity_type": entity_type,
                "id": id,
            }
        )
        if depth is not UNSET:
            field_dict["depth"] = depth

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_canonical_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        canonical_name = _parse_canonical_name(d.pop("canonical_name"))

        def _parse_entity_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        entity_type = _parse_entity_type(d.pop("entity_type"))

        id = UUID(d.pop("id"))

        depth = d.pop("depth", UNSET)

        traversed_entity = cls(
            canonical_name=canonical_name,
            entity_type=entity_type,
            id=id,
            depth=depth,
        )

        traversed_entity.additional_properties = d
        return traversed_entity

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
