from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.folder_out import FolderOut


T = TypeVar("T", bound="FolderRenamed")


@_attrs_define
class FolderRenamed:
    """
    Attributes:
        folder (FolderOut):
        old_name (str):
    """

    folder: FolderOut
    old_name: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        folder = self.folder.to_dict()

        old_name = self.old_name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "folder": folder,
                "old_name": old_name,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.folder_out import FolderOut  # noqa: PLC0415

        d = dict(src_dict)
        folder = FolderOut.from_dict(d.pop("folder"))

        old_name = d.pop("old_name")

        folder_renamed = cls(
            folder=folder,
            old_name=old_name,
        )

        folder_renamed.additional_properties = d
        return folder_renamed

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
