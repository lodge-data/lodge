from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="PublicAppAccess")


@_attrs_define
class PublicAppAccess:
    """Who may open the app, and where its users sign in.

    Attributes:
        mode (str):
        embed_origins (list[str] | Unset):
        sign_in_url (None | str | Unset):
    """

    mode: str
    embed_origins: list[str] | Unset = UNSET
    sign_in_url: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        mode = self.mode

        embed_origins: list[str] | Unset = UNSET
        if not isinstance(self.embed_origins, Unset):
            embed_origins = self.embed_origins

        sign_in_url: None | str | Unset
        if isinstance(self.sign_in_url, Unset):
            sign_in_url = UNSET
        else:
            sign_in_url = self.sign_in_url

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "mode": mode,
            }
        )
        if embed_origins is not UNSET:
            field_dict["embed_origins"] = embed_origins
        if sign_in_url is not UNSET:
            field_dict["sign_in_url"] = sign_in_url

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        mode = d.pop("mode")

        embed_origins = cast(list[str], d.pop("embed_origins", UNSET))

        def _parse_sign_in_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        sign_in_url = _parse_sign_in_url(d.pop("sign_in_url", UNSET))

        public_app_access = cls(
            mode=mode,
            embed_origins=embed_origins,
            sign_in_url=sign_in_url,
        )

        public_app_access.additional_properties = d
        return public_app_access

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
