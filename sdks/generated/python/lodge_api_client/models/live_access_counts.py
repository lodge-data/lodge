from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="LiveAccessCounts")


@_attrs_define
class LiveAccessCounts:
    """How many records of one kind a person can open now.

    Attributes:
        count (int):
        total (int):
        matches_preview (bool | None | Unset): Present when compared with an approved change.
        preview_count (int | None | Unset): What the approved change's preview expected.
    """

    count: int
    total: int
    matches_preview: bool | None | Unset = UNSET
    preview_count: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        count = self.count

        total = self.total

        matches_preview: bool | None | Unset
        if isinstance(self.matches_preview, Unset):
            matches_preview = UNSET
        else:
            matches_preview = self.matches_preview

        preview_count: int | None | Unset
        if isinstance(self.preview_count, Unset):
            preview_count = UNSET
        else:
            preview_count = self.preview_count

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "count": count,
                "total": total,
            }
        )
        if matches_preview is not UNSET:
            field_dict["matches_preview"] = matches_preview
        if preview_count is not UNSET:
            field_dict["preview_count"] = preview_count

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        count = d.pop("count")

        total = d.pop("total")

        def _parse_matches_preview(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        matches_preview = _parse_matches_preview(d.pop("matches_preview", UNSET))

        def _parse_preview_count(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        preview_count = _parse_preview_count(d.pop("preview_count", UNSET))

        live_access_counts = cls(
            count=count,
            total=total,
            matches_preview=matches_preview,
            preview_count=preview_count,
        )

        live_access_counts.additional_properties = d
        return live_access_counts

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
