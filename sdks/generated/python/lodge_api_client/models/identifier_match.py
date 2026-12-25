from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.identifier_match_matched_via import IdentifierMatchMatchedVia
from ..types import UNSET, Unset

T = TypeVar("T", bound="IdentifierMatch")


@_attrs_define
class IdentifierMatch:
    """
    Attributes:
        entity_id (UUID): The visible entity that answers to the value.
        entity_type (str):
        matched_via (IdentifierMatchMatchedVia): `direct`: the entity carries the identifier itself. `merged_member`:
            only an entity merged into it carried the identifier.
        merged_member_ids (list[UUID]): Entities merged into this one that carry the identifier. Also listed when
            `matched_via` is `direct` and a merged member carries the same value.
        canonical_name (None | str | Unset):
    """

    entity_id: UUID
    entity_type: str
    matched_via: IdentifierMatchMatchedVia
    merged_member_ids: list[UUID]
    canonical_name: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_id = str(self.entity_id)

        entity_type = self.entity_type

        matched_via = self.matched_via.value

        merged_member_ids = []
        for merged_member_ids_item_data in self.merged_member_ids:
            merged_member_ids_item = str(merged_member_ids_item_data)
            merged_member_ids.append(merged_member_ids_item)

        canonical_name: None | str | Unset
        if isinstance(self.canonical_name, Unset):
            canonical_name = UNSET
        else:
            canonical_name = self.canonical_name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_id": entity_id,
                "entity_type": entity_type,
                "matched_via": matched_via,
                "merged_member_ids": merged_member_ids,
            }
        )
        if canonical_name is not UNSET:
            field_dict["canonical_name"] = canonical_name

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        entity_id = UUID(d.pop("entity_id"))

        entity_type = d.pop("entity_type")

        matched_via = IdentifierMatchMatchedVia(d.pop("matched_via"))

        merged_member_ids = []
        _merged_member_ids = d.pop("merged_member_ids")
        for merged_member_ids_item_data in _merged_member_ids:
            merged_member_ids_item = UUID(merged_member_ids_item_data)

            merged_member_ids.append(merged_member_ids_item)

        def _parse_canonical_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        canonical_name = _parse_canonical_name(d.pop("canonical_name", UNSET))

        identifier_match = cls(
            entity_id=entity_id,
            entity_type=entity_type,
            matched_via=matched_via,
            merged_member_ids=merged_member_ids,
            canonical_name=canonical_name,
        )

        identifier_match.additional_properties = d
        return identifier_match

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
