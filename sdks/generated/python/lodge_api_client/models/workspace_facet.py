from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.asset_kind import AssetKind

T = TypeVar("T", bound="WorkspaceFacet")


@_attrs_define
class WorkspaceFacet:
    """
    Attributes:
        count (int):
        display_name (str):
        display_plural (str):
        icon (str):
        kind (AssetKind): Canonical discriminator for every addressable asset type.

            The string values are the stable identifiers used in polymorphic
            columns, API payloads, and URLs. Never rename a value — add a new
            member and migrate.
    """

    count: int
    display_name: str
    display_plural: str
    icon: str
    kind: AssetKind
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        count = self.count

        display_name = self.display_name

        display_plural = self.display_plural

        icon = self.icon

        kind = self.kind.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "count": count,
                "display_name": display_name,
                "display_plural": display_plural,
                "icon": icon,
                "kind": kind,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        count = d.pop("count")

        display_name = d.pop("display_name")

        display_plural = d.pop("display_plural")

        icon = d.pop("icon")

        kind = AssetKind(d.pop("kind"))

        workspace_facet = cls(
            count=count,
            display_name=display_name,
            display_plural=display_plural,
            icon=icon,
            kind=kind,
        )

        workspace_facet.additional_properties = d
        return workspace_facet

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
