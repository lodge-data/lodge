from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.drive_item import DriveItem


T = TypeVar("T", bound="SharedDrivePage")


@_attrs_define
class SharedDrivePage:
    """
    Attributes:
        drives (list[DriveItem]):
        next_page_token (None | str): null on the last page.
    """

    drives: list[DriveItem]
    next_page_token: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        drives = []
        for drives_item_data in self.drives:
            drives_item = drives_item_data.to_dict()
            drives.append(drives_item)

        next_page_token: None | str
        next_page_token = self.next_page_token

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "drives": drives,
                "next_page_token": next_page_token,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.drive_item import DriveItem  # noqa: PLC0415

        d = dict(src_dict)
        drives = []
        _drives = d.pop("drives")
        for drives_item_data in _drives:
            drives_item = DriveItem.from_dict(drives_item_data)

            drives.append(drives_item)

        def _parse_next_page_token(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        next_page_token = _parse_next_page_token(d.pop("next_page_token"))

        shared_drive_page = cls(
            drives=drives,
            next_page_token=next_page_token,
        )

        shared_drive_page.additional_properties = d
        return shared_drive_page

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
