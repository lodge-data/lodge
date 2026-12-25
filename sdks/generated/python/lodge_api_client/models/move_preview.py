from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="MovePreview")


@_attrs_define
class MovePreview:
    """
    Attributes:
        access_changed_count (int):
        confirmation_token (str):
        item_count (int):
        message (None | str):
        destination_name (None | str | Unset):
        entering_my_files_count (int | Unset):  Default: 0.
        leaving_my_files_count (int | Unset):  Default: 0.
    """

    access_changed_count: int
    confirmation_token: str
    item_count: int
    message: None | str
    destination_name: None | str | Unset = UNSET
    entering_my_files_count: int | Unset = 0
    leaving_my_files_count: int | Unset = 0
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        access_changed_count = self.access_changed_count

        confirmation_token = self.confirmation_token

        item_count = self.item_count

        message: None | str
        message = self.message

        destination_name: None | str | Unset
        if isinstance(self.destination_name, Unset):
            destination_name = UNSET
        else:
            destination_name = self.destination_name

        entering_my_files_count = self.entering_my_files_count

        leaving_my_files_count = self.leaving_my_files_count

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "access_changed_count": access_changed_count,
                "confirmation_token": confirmation_token,
                "item_count": item_count,
                "message": message,
            }
        )
        if destination_name is not UNSET:
            field_dict["destination_name"] = destination_name
        if entering_my_files_count is not UNSET:
            field_dict["entering_my_files_count"] = entering_my_files_count
        if leaving_my_files_count is not UNSET:
            field_dict["leaving_my_files_count"] = leaving_my_files_count

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        access_changed_count = d.pop("access_changed_count")

        confirmation_token = d.pop("confirmation_token")

        item_count = d.pop("item_count")

        def _parse_message(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        message = _parse_message(d.pop("message"))

        def _parse_destination_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        destination_name = _parse_destination_name(d.pop("destination_name", UNSET))

        entering_my_files_count = d.pop("entering_my_files_count", UNSET)

        leaving_my_files_count = d.pop("leaving_my_files_count", UNSET)

        move_preview = cls(
            access_changed_count=access_changed_count,
            confirmation_token=confirmation_token,
            item_count=item_count,
            message=message,
            destination_name=destination_name,
            entering_my_files_count=entering_my_files_count,
            leaving_my_files_count=leaving_my_files_count,
        )

        move_preview.additional_properties = d
        return move_preview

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
