from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.asset_kind import AssetKind
from ..types import UNSET, Unset

T = TypeVar("T", bound="AssetNoteUpsert")


@_attrs_define
class AssetNoteUpsert:
    """Request body for ``PUT /projects/{project_id}/notes``.

    ``if_match_version`` is optional; when provided, the endpoint
    rejects the write with 409 if the stored version has advanced.

        Attributes:
            asset_id (UUID):
            asset_kind (AssetKind): Canonical discriminator for every addressable asset type.

                The string values are the stable identifiers used in polymorphic
                columns, API payloads, and URLs. Never rename a value — add a new
                member and migrate.
            body (str):
            if_match_version (int | None | Unset):
    """

    asset_id: UUID
    asset_kind: AssetKind
    body: str
    if_match_version: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        asset_id = str(self.asset_id)

        asset_kind = self.asset_kind.value

        body = self.body

        if_match_version: int | None | Unset
        if isinstance(self.if_match_version, Unset):
            if_match_version = UNSET
        else:
            if_match_version = self.if_match_version

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "asset_id": asset_id,
                "asset_kind": asset_kind,
                "body": body,
            }
        )
        if if_match_version is not UNSET:
            field_dict["if_match_version"] = if_match_version

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        asset_id = UUID(d.pop("asset_id"))

        asset_kind = AssetKind(d.pop("asset_kind"))

        body = d.pop("body")

        def _parse_if_match_version(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        if_match_version = _parse_if_match_version(d.pop("if_match_version", UNSET))

        asset_note_upsert = cls(
            asset_id=asset_id,
            asset_kind=asset_kind,
            body=body,
            if_match_version=if_match_version,
        )

        asset_note_upsert.additional_properties = d
        return asset_note_upsert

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
