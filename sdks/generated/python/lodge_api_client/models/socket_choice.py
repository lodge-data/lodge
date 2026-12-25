from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="SocketChoice")


@_attrs_define
class SocketChoice:
    """
    Attributes:
        add (bool | Unset): Add the template's type under its name. Default: False.
        bind (None | str | Unset): Bind to this existing type.
        skip (bool | Unset): Install nothing that names this socket. Default: False.
    """

    add: bool | Unset = False
    bind: None | str | Unset = UNSET
    skip: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        add = self.add

        bind: None | str | Unset
        if isinstance(self.bind, Unset):
            bind = UNSET
        else:
            bind = self.bind

        skip = self.skip

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if add is not UNSET:
            field_dict["add"] = add
        if bind is not UNSET:
            field_dict["bind"] = bind
        if skip is not UNSET:
            field_dict["skip"] = skip

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        add = d.pop("add", UNSET)

        def _parse_bind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        bind = _parse_bind(d.pop("bind", UNSET))

        skip = d.pop("skip", UNSET)

        socket_choice = cls(
            add=add,
            bind=bind,
            skip=skip,
        )

        socket_choice.additional_properties = d
        return socket_choice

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
