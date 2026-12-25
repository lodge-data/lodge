from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.folder_out_kind import FolderOutKind
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.folder_path import FolderPath


T = TypeVar("T", bound="FolderOut")


@_attrs_define
class FolderOut:
    """
    Attributes:
        id (UUID):
        is_root (bool):
        name (str):
        parent_id (None | UUID):
        path (FolderPath): Ancestors from the highest one the caller can see down to the folder itself.

            ``truncated`` is true when a higher ancestor exists that the caller cannot see.
        restricted (bool):
        in_my_files (bool | Unset):  Default: False.
        kind (FolderOutKind | Unset):  Default: FolderOutKind.FOLDER.
        starred (bool | Unset):  Default: False.
    """

    id: UUID
    is_root: bool
    name: str
    parent_id: None | UUID
    path: FolderPath
    restricted: bool
    in_my_files: bool | Unset = False
    kind: FolderOutKind | Unset = FolderOutKind.FOLDER
    starred: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        id = str(self.id)

        is_root = self.is_root

        name = self.name

        parent_id: None | str
        if isinstance(self.parent_id, UUID):
            parent_id = str(self.parent_id)
        else:
            parent_id = self.parent_id

        path = self.path.to_dict()

        restricted = self.restricted

        in_my_files = self.in_my_files

        kind: str | Unset = UNSET
        if not isinstance(self.kind, Unset):
            kind = self.kind.value

        starred = self.starred

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "id": id,
                "is_root": is_root,
                "name": name,
                "parent_id": parent_id,
                "path": path,
                "restricted": restricted,
            }
        )
        if in_my_files is not UNSET:
            field_dict["in_my_files"] = in_my_files
        if kind is not UNSET:
            field_dict["kind"] = kind
        if starred is not UNSET:
            field_dict["starred"] = starred

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.folder_path import FolderPath  # noqa: PLC0415

        d = dict(src_dict)
        id = UUID(d.pop("id"))

        is_root = d.pop("is_root")

        name = d.pop("name")

        def _parse_parent_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                parent_id_type_0 = UUID(data)

                return parent_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        parent_id = _parse_parent_id(d.pop("parent_id"))

        path = FolderPath.from_dict(d.pop("path"))

        restricted = d.pop("restricted")

        in_my_files = d.pop("in_my_files", UNSET)

        _kind = d.pop("kind", UNSET)
        kind: FolderOutKind | Unset
        if isinstance(_kind, Unset):
            kind = UNSET
        else:
            kind = FolderOutKind(_kind)

        starred = d.pop("starred", UNSET)

        folder_out = cls(
            id=id,
            is_root=is_root,
            name=name,
            parent_id=parent_id,
            path=path,
            restricted=restricted,
            in_my_files=in_my_files,
            kind=kind,
            starred=starred,
        )

        folder_out.additional_properties = d
        return folder_out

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
