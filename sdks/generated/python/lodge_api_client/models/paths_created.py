from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.paths_created_folders import PathsCreatedFolders


T = TypeVar("T", bound="PathsCreated")


@_attrs_define
class PathsCreated:
    """
    Attributes:
        folders (PathsCreatedFolders):
    """

    folders: PathsCreatedFolders
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        folders = self.folders.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "folders": folders,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.paths_created_folders import PathsCreatedFolders  # noqa: PLC0415

        d = dict(src_dict)
        folders = PathsCreatedFolders.from_dict(d.pop("folders"))

        paths_created = cls(
            folders=folders,
        )

        paths_created.additional_properties = d
        return paths_created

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
