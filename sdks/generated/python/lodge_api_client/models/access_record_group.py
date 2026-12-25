from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AccessRecordGroup")


@_attrs_define
class AccessRecordGroup:
    """A kind of record people are counted against, such as athletes.

    Attributes:
        asset_kind (str):
        entity_type (None | str):
        key (str):
        plural (str):
        singular (str):
        total (int):
    """

    asset_kind: str
    entity_type: None | str
    key: str
    plural: str
    singular: str
    total: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        asset_kind = self.asset_kind

        entity_type: None | str
        entity_type = self.entity_type

        key = self.key

        plural = self.plural

        singular = self.singular

        total = self.total

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "asset_kind": asset_kind,
                "entity_type": entity_type,
                "key": key,
                "plural": plural,
                "singular": singular,
                "total": total,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        asset_kind = d.pop("asset_kind")

        def _parse_entity_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        entity_type = _parse_entity_type(d.pop("entity_type"))

        key = d.pop("key")

        plural = d.pop("plural")

        singular = d.pop("singular")

        total = d.pop("total")

        access_record_group = cls(
            asset_kind=asset_kind,
            entity_type=entity_type,
            key=key,
            plural=plural,
            singular=singular,
            total=total,
        )

        access_record_group.additional_properties = d
        return access_record_group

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
