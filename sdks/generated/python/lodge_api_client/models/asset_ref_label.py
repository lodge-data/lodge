from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.asset_kind import AssetKind

T = TypeVar("T", bound="AssetRefLabel")


@_attrs_define
class AssetRefLabel:
    """A named reference to another asset in the same project.

    Attributes:
        id (UUID):
        kind (AssetKind): Canonical discriminator for every addressable asset type.

            The string values are the stable identifiers used in polymorphic
            columns, API payloads, and URLs. Never rename a value — add a new
            member and migrate.
        name (str):
    """

    id: UUID
    kind: AssetKind
    name: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        id = str(self.id)

        kind = self.kind.value

        name = self.name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
                "kind": kind,
                "name": name,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        id = UUID(d.pop("id"))

        kind = AssetKind(d.pop("kind"))

        name = d.pop("name")

        asset_ref_label = cls(
            id=id,
            kind=kind,
            name=name,
        )

        asset_ref_label.additional_properties = d
        return asset_ref_label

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
