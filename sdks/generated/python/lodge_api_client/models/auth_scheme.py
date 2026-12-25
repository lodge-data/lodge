from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="AuthScheme")


@_attrs_define
class AuthScheme:
    """What one way of signing in to a source needs from the person connecting it.

    Attributes:
        title (str): How the choice reads to a person, e.g. "Bearer token".
        credentials (list[str] | Unset): credentials_schema keys this scheme requires.
        optional_settings (list[str] | Unset): Non-secret config_json keys this scheme can use but does not require.
        settings (list[str] | Unset): Non-secret config_json keys this scheme requires, e.g. a header name.
    """

    title: str
    credentials: list[str] | Unset = UNSET
    optional_settings: list[str] | Unset = UNSET
    settings: list[str] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        title = self.title

        credentials: list[str] | Unset = UNSET
        if not isinstance(self.credentials, Unset):
            credentials = self.credentials

        optional_settings: list[str] | Unset = UNSET
        if not isinstance(self.optional_settings, Unset):
            optional_settings = self.optional_settings

        settings: list[str] | Unset = UNSET
        if not isinstance(self.settings, Unset):
            settings = self.settings

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "title": title,
            }
        )
        if credentials is not UNSET:
            field_dict["credentials"] = credentials
        if optional_settings is not UNSET:
            field_dict["optional_settings"] = optional_settings
        if settings is not UNSET:
            field_dict["settings"] = settings

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        title = d.pop("title")

        credentials = cast(list[str], d.pop("credentials", UNSET))

        optional_settings = cast(list[str], d.pop("optional_settings", UNSET))

        settings = cast(list[str], d.pop("settings", UNSET))

        auth_scheme = cls(
            title=title,
            credentials=credentials,
            optional_settings=optional_settings,
            settings=settings,
        )

        auth_scheme.additional_properties = d
        return auth_scheme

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
