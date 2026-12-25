from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.asset_kind import AssetKind
from ..types import UNSET, Unset

T = TypeVar("T", bound="AssetCustomFieldValueUpsert")


@_attrs_define
class AssetCustomFieldValueUpsert:
    """User request body to set a value for one field on one asset.

    Attributes:
        asset_id (UUID):
        asset_kind (AssetKind): Canonical discriminator for every addressable asset type.

            The string values are the stable identifiers used in polymorphic
            columns, API payloads, and URLs. Never rename a value — add a new
            member and migrate.
        field_name (str):
        value (Any | Unset):
    """

    asset_id: UUID
    asset_kind: AssetKind
    field_name: str
    value: Any | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        asset_id = str(self.asset_id)

        asset_kind = self.asset_kind.value

        field_name = self.field_name

        value = self.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "asset_id": asset_id,
                "asset_kind": asset_kind,
                "field_name": field_name,
            }
        )
        if value is not UNSET:
            field_dict["value"] = value

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        asset_id = UUID(d.pop("asset_id"))

        asset_kind = AssetKind(d.pop("asset_kind"))

        field_name = d.pop("field_name")

        value = d.pop("value", UNSET)

        asset_custom_field_value_upsert = cls(
            asset_id=asset_id,
            asset_kind=asset_kind,
            field_name=field_name,
            value=value,
        )

        asset_custom_field_value_upsert.additional_properties = d
        return asset_custom_field_value_upsert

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
