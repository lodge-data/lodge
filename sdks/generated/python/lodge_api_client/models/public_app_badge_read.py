from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="PublicAppBadgeRead")


@_attrs_define
class PublicAppBadgeRead:
    """What the badge link carries. ``null`` in its place means the badge is hidden.

    Attributes:
        app_id (UUID): The app's id, the badge link's default campaign.
        referral_code (None | str): The app's opaque referral code, or null when the app has none yet. It names the app
            only to Lodge and grants nothing.
        utm_campaign (None | str | Unset): The link's utm_campaign, or null for the default, the app's id.
        utm_source (None | str | Unset): The link's utm_source, or null for the default, 'built_with_lodge'.
    """

    app_id: UUID
    referral_code: None | str
    utm_campaign: None | str | Unset = UNSET
    utm_source: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        app_id = str(self.app_id)

        referral_code: None | str
        referral_code = self.referral_code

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
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "app_id": app_id,
                "referral_code": referral_code,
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
        app_id = UUID(d.pop("app_id"))

        def _parse_referral_code(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        referral_code = _parse_referral_code(d.pop("referral_code"))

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

        public_app_badge_read = cls(
            app_id=app_id,
            referral_code=referral_code,
            utm_campaign=utm_campaign,
            utm_source=utm_source,
        )

        public_app_badge_read.additional_properties = d
        return public_app_badge_read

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
