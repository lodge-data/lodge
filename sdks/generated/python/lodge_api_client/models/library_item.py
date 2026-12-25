from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.library_item_folder_kind_type_0 import LibraryItemFolderKindType0
from ..models.library_item_item_type import LibraryItemItemType
from ..models.library_item_transfers_item import LibraryItemTransfersItem
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.asset_descriptor import AssetDescriptor
    from ..models.folder_path import FolderPath
    from ..models.shortcut_target import ShortcutTarget


T = TypeVar("T", bound="LibraryItem")


@_attrs_define
class LibraryItem:
    """One row of a folder listing, a search, the trash, Starred or Recent.

    Attributes:
        created_at (datetime.datetime):
        id (UUID):
        item_type (LibraryItemItemType):
        modified_at (datetime.datetime):
        name (str):
        type_ (str):
        asset (AssetDescriptor | None | Unset):
        days_remaining (int | None | Unset):
        folder_id (None | Unset | UUID):
        folder_kind (LibraryItemFolderKindType0 | None | Unset):
        has_subfolders (bool | None | Unset):
        note (None | str | Unset):
        owner_id (None | Unset | UUID):
        owner_name (None | str | Unset):
        path (FolderPath | None | Unset):
        restricted (bool | Unset):  Default: False.
        shared_at (datetime.datetime | None | Unset):
        shortcut (None | ShortcutTarget | Unset):
        starred (bool | Unset):  Default: False.
        transfers (list[LibraryItemTransfersItem] | Unset):
        trash_id (None | Unset | UUID):
        trashed_at (datetime.datetime | None | Unset):
    """

    created_at: datetime.datetime
    id: UUID
    item_type: LibraryItemItemType
    modified_at: datetime.datetime
    name: str
    type_: str
    asset: AssetDescriptor | None | Unset = UNSET
    days_remaining: int | None | Unset = UNSET
    folder_id: None | Unset | UUID = UNSET
    folder_kind: LibraryItemFolderKindType0 | None | Unset = UNSET
    has_subfolders: bool | None | Unset = UNSET
    note: None | str | Unset = UNSET
    owner_id: None | Unset | UUID = UNSET
    owner_name: None | str | Unset = UNSET
    path: FolderPath | None | Unset = UNSET
    restricted: bool | Unset = False
    shared_at: datetime.datetime | None | Unset = UNSET
    shortcut: None | ShortcutTarget | Unset = UNSET
    starred: bool | Unset = False
    transfers: list[LibraryItemTransfersItem] | Unset = UNSET
    trash_id: None | Unset | UUID = UNSET
    trashed_at: datetime.datetime | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.asset_descriptor import AssetDescriptor  # noqa: PLC0415
        from ..models.folder_path import FolderPath  # noqa: PLC0415
        from ..models.shortcut_target import ShortcutTarget  # noqa: PLC0415

        created_at = self.created_at.isoformat()

        id = str(self.id)

        item_type = self.item_type.value

        modified_at = self.modified_at.isoformat()

        name = self.name

        type_ = self.type_

        asset: dict[str, Any] | None | Unset
        if isinstance(self.asset, Unset):
            asset = UNSET
        elif isinstance(self.asset, AssetDescriptor):
            asset = self.asset.to_dict()
        else:
            asset = self.asset

        days_remaining: int | None | Unset
        if isinstance(self.days_remaining, Unset):
            days_remaining = UNSET
        else:
            days_remaining = self.days_remaining

        folder_id: None | str | Unset
        if isinstance(self.folder_id, Unset):
            folder_id = UNSET
        elif isinstance(self.folder_id, UUID):
            folder_id = str(self.folder_id)
        else:
            folder_id = self.folder_id

        folder_kind: None | str | Unset
        if isinstance(self.folder_kind, Unset):
            folder_kind = UNSET
        elif isinstance(self.folder_kind, LibraryItemFolderKindType0):
            folder_kind = self.folder_kind.value
        else:
            folder_kind = self.folder_kind

        has_subfolders: bool | None | Unset
        if isinstance(self.has_subfolders, Unset):
            has_subfolders = UNSET
        else:
            has_subfolders = self.has_subfolders

        note: None | str | Unset
        if isinstance(self.note, Unset):
            note = UNSET
        else:
            note = self.note

        owner_id: None | str | Unset
        if isinstance(self.owner_id, Unset):
            owner_id = UNSET
        elif isinstance(self.owner_id, UUID):
            owner_id = str(self.owner_id)
        else:
            owner_id = self.owner_id

        owner_name: None | str | Unset
        if isinstance(self.owner_name, Unset):
            owner_name = UNSET
        else:
            owner_name = self.owner_name

        path: dict[str, Any] | None | Unset
        if isinstance(self.path, Unset):
            path = UNSET
        elif isinstance(self.path, FolderPath):
            path = self.path.to_dict()
        else:
            path = self.path

        restricted = self.restricted

        shared_at: None | str | Unset
        if isinstance(self.shared_at, Unset):
            shared_at = UNSET
        elif isinstance(self.shared_at, datetime.datetime):
            shared_at = self.shared_at.isoformat()
        else:
            shared_at = self.shared_at

        shortcut: dict[str, Any] | None | Unset
        if isinstance(self.shortcut, Unset):
            shortcut = UNSET
        elif isinstance(self.shortcut, ShortcutTarget):
            shortcut = self.shortcut.to_dict()
        else:
            shortcut = self.shortcut

        starred = self.starred

        transfers: list[str] | Unset = UNSET
        if not isinstance(self.transfers, Unset):
            transfers = []
            for transfers_item_data in self.transfers:
                transfers_item = transfers_item_data.value
                transfers.append(transfers_item)

        trash_id: None | str | Unset
        if isinstance(self.trash_id, Unset):
            trash_id = UNSET
        elif isinstance(self.trash_id, UUID):
            trash_id = str(self.trash_id)
        else:
            trash_id = self.trash_id

        trashed_at: None | str | Unset
        if isinstance(self.trashed_at, Unset):
            trashed_at = UNSET
        elif isinstance(self.trashed_at, datetime.datetime):
            trashed_at = self.trashed_at.isoformat()
        else:
            trashed_at = self.trashed_at

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "created_at": created_at,
                "id": id,
                "item_type": item_type,
                "modified_at": modified_at,
                "name": name,
                "type": type_,
            }
        )
        if asset is not UNSET:
            field_dict["asset"] = asset
        if days_remaining is not UNSET:
            field_dict["days_remaining"] = days_remaining
        if folder_id is not UNSET:
            field_dict["folder_id"] = folder_id
        if folder_kind is not UNSET:
            field_dict["folder_kind"] = folder_kind
        if has_subfolders is not UNSET:
            field_dict["has_subfolders"] = has_subfolders
        if note is not UNSET:
            field_dict["note"] = note
        if owner_id is not UNSET:
            field_dict["owner_id"] = owner_id
        if owner_name is not UNSET:
            field_dict["owner_name"] = owner_name
        if path is not UNSET:
            field_dict["path"] = path
        if restricted is not UNSET:
            field_dict["restricted"] = restricted
        if shared_at is not UNSET:
            field_dict["shared_at"] = shared_at
        if shortcut is not UNSET:
            field_dict["shortcut"] = shortcut
        if starred is not UNSET:
            field_dict["starred"] = starred
        if transfers is not UNSET:
            field_dict["transfers"] = transfers
        if trash_id is not UNSET:
            field_dict["trash_id"] = trash_id
        if trashed_at is not UNSET:
            field_dict["trashed_at"] = trashed_at

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.asset_descriptor import AssetDescriptor  # noqa: PLC0415
        from ..models.folder_path import FolderPath  # noqa: PLC0415
        from ..models.shortcut_target import ShortcutTarget  # noqa: PLC0415

        d = dict(src_dict)
        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        id = UUID(d.pop("id"))

        item_type = LibraryItemItemType(d.pop("item_type"))

        modified_at = datetime.datetime.fromisoformat(d.pop("modified_at"))

        name = d.pop("name")

        type_ = d.pop("type")

        def _parse_asset(data: object) -> AssetDescriptor | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                asset_type_0 = AssetDescriptor.from_dict(data)

                return asset_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AssetDescriptor | None | Unset, data)

        asset = _parse_asset(d.pop("asset", UNSET))

        def _parse_days_remaining(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        days_remaining = _parse_days_remaining(d.pop("days_remaining", UNSET))

        def _parse_folder_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                folder_id_type_0 = UUID(data)

                return folder_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        folder_id = _parse_folder_id(d.pop("folder_id", UNSET))

        def _parse_folder_kind(data: object) -> LibraryItemFolderKindType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                folder_kind_type_0 = LibraryItemFolderKindType0(data)

                return folder_kind_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(LibraryItemFolderKindType0 | None | Unset, data)

        folder_kind = _parse_folder_kind(d.pop("folder_kind", UNSET))

        def _parse_has_subfolders(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        has_subfolders = _parse_has_subfolders(d.pop("has_subfolders", UNSET))

        def _parse_note(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        note = _parse_note(d.pop("note", UNSET))

        def _parse_owner_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                owner_id_type_0 = UUID(data)

                return owner_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        owner_id = _parse_owner_id(d.pop("owner_id", UNSET))

        def _parse_owner_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        owner_name = _parse_owner_name(d.pop("owner_name", UNSET))

        def _parse_path(data: object) -> FolderPath | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                path_type_0 = FolderPath.from_dict(data)

                return path_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(FolderPath | None | Unset, data)

        path = _parse_path(d.pop("path", UNSET))

        restricted = d.pop("restricted", UNSET)

        def _parse_shared_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                shared_at_type_0 = datetime.datetime.fromisoformat(data)

                return shared_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        shared_at = _parse_shared_at(d.pop("shared_at", UNSET))

        def _parse_shortcut(data: object) -> None | ShortcutTarget | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                shortcut_type_0 = ShortcutTarget.from_dict(data)

                return shortcut_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ShortcutTarget | Unset, data)

        shortcut = _parse_shortcut(d.pop("shortcut", UNSET))

        starred = d.pop("starred", UNSET)

        _transfers = d.pop("transfers", UNSET)
        transfers: list[LibraryItemTransfersItem] | Unset = UNSET
        if _transfers is not UNSET:
            transfers = []
            for transfers_item_data in _transfers:
                transfers_item = LibraryItemTransfersItem(transfers_item_data)

                transfers.append(transfers_item)

        def _parse_trash_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                trash_id_type_0 = UUID(data)

                return trash_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        trash_id = _parse_trash_id(d.pop("trash_id", UNSET))

        def _parse_trashed_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                trashed_at_type_0 = datetime.datetime.fromisoformat(data)

                return trashed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        trashed_at = _parse_trashed_at(d.pop("trashed_at", UNSET))

        library_item = cls(
            created_at=created_at,
            id=id,
            item_type=item_type,
            modified_at=modified_at,
            name=name,
            type_=type_,
            asset=asset,
            days_remaining=days_remaining,
            folder_id=folder_id,
            folder_kind=folder_kind,
            has_subfolders=has_subfolders,
            note=note,
            owner_id=owner_id,
            owner_name=owner_name,
            path=path,
            restricted=restricted,
            shared_at=shared_at,
            shortcut=shortcut,
            starred=starred,
            transfers=transfers,
            trash_id=trash_id,
            trashed_at=trashed_at,
        )

        library_item.additional_properties = d
        return library_item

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
