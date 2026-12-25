from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AssetVersionSummary")


@_attrs_define
class AssetVersionSummary:
    """Lightweight listing row — omits ``snapshot`` so list
    responses don't serialize every frozen blob. History-browser
    UIs hit this for the timeline + fetch the full row on click.

        Attributes:
            asset_id (UUID):
            asset_kind (str):
            created_at (datetime.datetime):
            created_by (None | UUID):
            id (UUID):
            label (None | str):
            version_number (int):
    """

    asset_id: UUID
    asset_kind: str
    created_at: datetime.datetime
    created_by: None | UUID
    id: UUID
    label: None | str
    version_number: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        asset_id = str(self.asset_id)

        asset_kind = self.asset_kind

        created_at = self.created_at.isoformat()

        created_by: None | str
        if isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        id = str(self.id)

        label: None | str
        label = self.label

        version_number = self.version_number

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "asset_id": asset_id,
                "asset_kind": asset_kind,
                "created_at": created_at,
                "created_by": created_by,
                "id": id,
                "label": label,
                "version_number": version_number,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        asset_id = UUID(d.pop("asset_id"))

        asset_kind = d.pop("asset_kind")

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_created_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_by_type_0 = UUID(data)

                return created_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        created_by = _parse_created_by(d.pop("created_by"))

        id = UUID(d.pop("id"))

        def _parse_label(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        label = _parse_label(d.pop("label"))

        version_number = d.pop("version_number")

        asset_version_summary = cls(
            asset_id=asset_id,
            asset_kind=asset_kind,
            created_at=created_at,
            created_by=created_by,
            id=id,
            label=label,
            version_number=version_number,
        )

        asset_version_summary.additional_properties = d
        return asset_version_summary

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
