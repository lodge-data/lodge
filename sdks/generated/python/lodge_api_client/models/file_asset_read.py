from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.file_asset_read_extra_metadata_type_0 import FileAssetReadExtraMetadataType0


T = TypeVar("T", bound="FileAssetRead")


@_attrs_define
class FileAssetRead:
    """
    Attributes:
        content_type (str):
        filename (str):
        id (UUID):
        name (str):
        project_id (None | UUID):
        size_bytes (int):
        archived_at (datetime.datetime | None | Unset):
        content_hash (None | str | Unset):
        deleted_at (datetime.datetime | None | Unset):
        extra_metadata (FileAssetReadExtraMetadataType0 | None | Unset):
        has_blob (bool | Unset):  Default: False.
        project_branch_id (None | Unset | UUID):
    """

    content_type: str
    filename: str
    id: UUID
    name: str
    project_id: None | UUID
    size_bytes: int
    archived_at: datetime.datetime | None | Unset = UNSET
    content_hash: None | str | Unset = UNSET
    deleted_at: datetime.datetime | None | Unset = UNSET
    extra_metadata: FileAssetReadExtraMetadataType0 | None | Unset = UNSET
    has_blob: bool | Unset = False
    project_branch_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.file_asset_read_extra_metadata_type_0 import FileAssetReadExtraMetadataType0  # noqa: PLC0415

        content_type = self.content_type

        filename = self.filename

        id = str(self.id)

        name = self.name

        project_id: None | str
        if isinstance(self.project_id, UUID):
            project_id = str(self.project_id)
        else:
            project_id = self.project_id

        size_bytes = self.size_bytes

        archived_at: None | str | Unset
        if isinstance(self.archived_at, Unset):
            archived_at = UNSET
        elif isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        content_hash: None | str | Unset
        if isinstance(self.content_hash, Unset):
            content_hash = UNSET
        else:
            content_hash = self.content_hash

        deleted_at: None | str | Unset
        if isinstance(self.deleted_at, Unset):
            deleted_at = UNSET
        elif isinstance(self.deleted_at, datetime.datetime):
            deleted_at = self.deleted_at.isoformat()
        else:
            deleted_at = self.deleted_at

        extra_metadata: dict[str, Any] | None | Unset
        if isinstance(self.extra_metadata, Unset):
            extra_metadata = UNSET
        elif isinstance(self.extra_metadata, FileAssetReadExtraMetadataType0):
            extra_metadata = self.extra_metadata.to_dict()
        else:
            extra_metadata = self.extra_metadata

        has_blob = self.has_blob

        project_branch_id: None | str | Unset
        if isinstance(self.project_branch_id, Unset):
            project_branch_id = UNSET
        elif isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "content_type": content_type,
                "filename": filename,
                "id": id,
                "name": name,
                "project_id": project_id,
                "size_bytes": size_bytes,
            }
        )
        if archived_at is not UNSET:
            field_dict["archived_at"] = archived_at
        if content_hash is not UNSET:
            field_dict["content_hash"] = content_hash
        if deleted_at is not UNSET:
            field_dict["deleted_at"] = deleted_at
        if extra_metadata is not UNSET:
            field_dict["extra_metadata"] = extra_metadata
        if has_blob is not UNSET:
            field_dict["has_blob"] = has_blob
        if project_branch_id is not UNSET:
            field_dict["project_branch_id"] = project_branch_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.file_asset_read_extra_metadata_type_0 import FileAssetReadExtraMetadataType0  # noqa: PLC0415

        d = dict(src_dict)
        content_type = d.pop("content_type")

        filename = d.pop("filename")

        id = UUID(d.pop("id"))

        name = d.pop("name")

        def _parse_project_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_id_type_0 = UUID(data)

                return project_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        project_id = _parse_project_id(d.pop("project_id"))

        size_bytes = d.pop("size_bytes")

        def _parse_archived_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                archived_at_type_0 = datetime.datetime.fromisoformat(data)

                return archived_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        archived_at = _parse_archived_at(d.pop("archived_at", UNSET))

        def _parse_content_hash(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        content_hash = _parse_content_hash(d.pop("content_hash", UNSET))

        def _parse_deleted_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                deleted_at_type_0 = datetime.datetime.fromisoformat(data)

                return deleted_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        deleted_at = _parse_deleted_at(d.pop("deleted_at", UNSET))

        def _parse_extra_metadata(data: object) -> FileAssetReadExtraMetadataType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                extra_metadata_type_0 = FileAssetReadExtraMetadataType0.from_dict(data)

                return extra_metadata_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(FileAssetReadExtraMetadataType0 | None | Unset, data)

        extra_metadata = _parse_extra_metadata(d.pop("extra_metadata", UNSET))

        has_blob = d.pop("has_blob", UNSET)

        def _parse_project_branch_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_branch_id_type_0 = UUID(data)

                return project_branch_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        project_branch_id = _parse_project_branch_id(d.pop("project_branch_id", UNSET))

        file_asset_read = cls(
            content_type=content_type,
            filename=filename,
            id=id,
            name=name,
            project_id=project_id,
            size_bytes=size_bytes,
            archived_at=archived_at,
            content_hash=content_hash,
            deleted_at=deleted_at,
            extra_metadata=extra_metadata,
            has_blob=has_blob,
            project_branch_id=project_branch_id,
        )

        file_asset_read.additional_properties = d
        return file_asset_read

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
