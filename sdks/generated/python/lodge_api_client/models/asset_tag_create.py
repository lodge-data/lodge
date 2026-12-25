from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.asset_kind import AssetKind
from ..types import UNSET, Unset

T = TypeVar("T", bound="AssetTagCreate")


@_attrs_define
class AssetTagCreate:
    """Request body for ``POST /projects/{project_id}/tags``.

    Attributes:
        asset_id (UUID):
        asset_kind (AssetKind): Canonical discriminator for every addressable asset type.

            The string values are the stable identifiers used in polymorphic
            columns, API payloads, and URLs. Never rename a value — add a new
            member and migrate.
        label (str):
        color (None | str | Unset):
    """

    asset_id: UUID
    asset_kind: AssetKind
    label: str
    color: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        asset_id = str(self.asset_id)

        asset_kind = self.asset_kind.value

        label = self.label

        color: None | str | Unset
        if isinstance(self.color, Unset):
            color = UNSET
        else:
            color = self.color

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "asset_id": asset_id,
                "asset_kind": asset_kind,
                "label": label,
            }
        )
        if color is not UNSET:
            field_dict["color"] = color

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        asset_id = UUID(d.pop("asset_id"))

        asset_kind = AssetKind(d.pop("asset_kind"))

        label = d.pop("label")

        def _parse_color(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        color = _parse_color(d.pop("color", UNSET))

        asset_tag_create = cls(
            asset_id=asset_id,
            asset_kind=asset_kind,
            label=label,
            color=color,
        )

        asset_tag_create.additional_properties = d
        return asset_tag_create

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
