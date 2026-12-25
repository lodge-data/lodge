from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ViewerGuest")


@_attrs_define
class ViewerGuest:
    """
    Attributes:
        display_name (str):
        id (str):
        method (str):
        email (None | str | Unset):
        is_minor (bool | Unset):  Default: False.
    """

    display_name: str
    id: str
    method: str
    email: None | str | Unset = UNSET
    is_minor: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        display_name = self.display_name

        id = self.id

        method = self.method

        email: None | str | Unset
        if isinstance(self.email, Unset):
            email = UNSET
        else:
            email = self.email

        is_minor = self.is_minor

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "display_name": display_name,
                "id": id,
                "method": method,
            }
        )
        if email is not UNSET:
            field_dict["email"] = email
        if is_minor is not UNSET:
            field_dict["is_minor"] = is_minor

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        display_name = d.pop("display_name")

        id = d.pop("id")

        method = d.pop("method")

        def _parse_email(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        email = _parse_email(d.pop("email", UNSET))

        is_minor = d.pop("is_minor", UNSET)

        viewer_guest = cls(
            display_name=display_name,
            id=id,
            method=method,
            email=email,
            is_minor=is_minor,
        )

        viewer_guest.additional_properties = d
        return viewer_guest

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
