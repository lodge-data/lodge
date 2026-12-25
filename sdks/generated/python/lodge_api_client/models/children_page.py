from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.folder_out import FolderOut
    from ..models.library_item import LibraryItem


T = TypeVar("T", bound="ChildrenPage")


@_attrs_define
class ChildrenPage:
    """
    Attributes:
        folder (FolderOut):
        has_more (bool):
        items (list[LibraryItem]):
        limit (int):
        offset (int):
    """

    folder: FolderOut
    has_more: bool
    items: list[LibraryItem]
    limit: int
    offset: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        folder = self.folder.to_dict()

        has_more = self.has_more

        items = []
        for items_item_data in self.items:
            items_item = items_item_data.to_dict()
            items.append(items_item)

        limit = self.limit

        offset = self.offset

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "folder": folder,
                "has_more": has_more,
                "items": items,
                "limit": limit,
                "offset": offset,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.folder_out import FolderOut  # noqa: PLC0415
        from ..models.library_item import LibraryItem  # noqa: PLC0415

        d = dict(src_dict)
        folder = FolderOut.from_dict(d.pop("folder"))

        has_more = d.pop("has_more")

        items = []
        _items = d.pop("items")
        for items_item_data in _items:
            items_item = LibraryItem.from_dict(items_item_data)

            items.append(items_item)

        limit = d.pop("limit")

        offset = d.pop("offset")

        children_page = cls(
            folder=folder,
            has_more=has_more,
            items=items,
            limit=limit,
            offset=offset,
        )

        children_page.additional_properties = d
        return children_page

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
