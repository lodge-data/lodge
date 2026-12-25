from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

T = TypeVar("T", bound="PublicAppBadgeUpdate")


@_attrs_define
class PublicAppBadgeUpdate:
    """
    Attributes:
        shown (bool):
        utm_campaign (None | str | Unset): A lowercase slug the badge's signup link carries. Null restores the default,
            the app's id. Left out, it keeps its current value.
        utm_source (None | str | Unset): A lowercase slug the badge's signup link carries. Null restores the default,
            'built_with_lodge'. Left out, it keeps its current value.
    """

    shown: bool
    utm_campaign: None | str | Unset = UNSET
    utm_source: None | str | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        shown = self.shown

        utm_campaign: None | str | Unset
        if isinstance(self.utm_campaign, Unset):
            utm_campaign = UNSET
        else:
            utm_campaign = self.utm_campaign

        utm_source: None | str | Unset
        if isinstance(self.utm_source, Unset):
            utm_source = UNSET
        else:
            utm_source = self.utm_source

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "shown": shown,
            }
        )
        if utm_campaign is not UNSET:
            field_dict["utm_campaign"] = utm_campaign
        if utm_source is not UNSET:
            field_dict["utm_source"] = utm_source

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        shown = d.pop("shown")

        def _parse_utm_campaign(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        utm_campaign = _parse_utm_campaign(d.pop("utm_campaign", UNSET))

        def _parse_utm_source(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        utm_source = _parse_utm_source(d.pop("utm_source", UNSET))

        public_app_badge_update = cls(
            shown=shown,
            utm_campaign=utm_campaign,
            utm_source=utm_source,
        )

        return public_app_badge_update
