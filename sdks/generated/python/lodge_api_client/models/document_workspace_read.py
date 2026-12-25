from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.document_workspace_read_content_format import DocumentWorkspaceReadContentFormat
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.document_workspace_read_legacy_blocknote_json import DocumentWorkspaceReadLegacyBlocknoteJson
    from ..models.document_workspace_read_settings_json import DocumentWorkspaceReadSettingsJson


T = TypeVar("T", bound="DocumentWorkspaceRead")


@_attrs_define
class DocumentWorkspaceRead:
    """
    Attributes:
        archived_at (datetime.datetime | None):
        content_format (DocumentWorkspaceReadContentFormat):
        created_at (datetime.datetime):
        created_by (None | UUID):
        description (None | str):
        id (UUID):
        legacy_blocknote_json (DocumentWorkspaceReadLegacyBlocknoteJson):
        materialized_text (str):
        name (str):
        project_id (UUID):
        settings_json (DocumentWorkspaceReadSettingsJson):
        source_document_id (None | UUID):
        source_document_version_id (None | UUID):
        updated_at (datetime.datetime):
        blob_etag (None | str | Unset):
        blob_key (None | str | Unset):
        format_ (None | str | Unset):
        project_branch_id (None | Unset | UUID):
        size_bytes (int | None | Unset):
    """

    archived_at: datetime.datetime | None
    content_format: DocumentWorkspaceReadContentFormat
    created_at: datetime.datetime
    created_by: None | UUID
    description: None | str
    id: UUID
    legacy_blocknote_json: DocumentWorkspaceReadLegacyBlocknoteJson
    materialized_text: str
    name: str
    project_id: UUID
    settings_json: DocumentWorkspaceReadSettingsJson
    source_document_id: None | UUID
    source_document_version_id: None | UUID
    updated_at: datetime.datetime
    blob_etag: None | str | Unset = UNSET
    blob_key: None | str | Unset = UNSET
    format_: None | str | Unset = UNSET
    project_branch_id: None | Unset | UUID = UNSET
    size_bytes: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        archived_at: None | str
        if isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        content_format = self.content_format.value

        created_at = self.created_at.isoformat()

        created_by: None | str
        if isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        description: None | str
        description = self.description

        id = str(self.id)

        legacy_blocknote_json = self.legacy_blocknote_json.to_dict()

        materialized_text = self.materialized_text

        name = self.name

        project_id = str(self.project_id)

        settings_json = self.settings_json.to_dict()

        source_document_id: None | str
        if isinstance(self.source_document_id, UUID):
            source_document_id = str(self.source_document_id)
        else:
            source_document_id = self.source_document_id

        source_document_version_id: None | str
        if isinstance(self.source_document_version_id, UUID):
            source_document_version_id = str(self.source_document_version_id)
        else:
            source_document_version_id = self.source_document_version_id

        updated_at = self.updated_at.isoformat()

        blob_etag: None | str | Unset
        if isinstance(self.blob_etag, Unset):
            blob_etag = UNSET
        else:
            blob_etag = self.blob_etag

        blob_key: None | str | Unset
        if isinstance(self.blob_key, Unset):
            blob_key = UNSET
        else:
            blob_key = self.blob_key

        format_: None | str | Unset
        if isinstance(self.format_, Unset):
            format_ = UNSET
        else:
            format_ = self.format_

        project_branch_id: None | str | Unset
        if isinstance(self.project_branch_id, Unset):
            project_branch_id = UNSET
        elif isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        size_bytes: int | None | Unset
        if isinstance(self.size_bytes, Unset):
            size_bytes = UNSET
        else:
            size_bytes = self.size_bytes

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "archived_at": archived_at,
                "content_format": content_format,
                "created_at": created_at,
                "created_by": created_by,
                "description": description,
                "id": id,
                "legacy_blocknote_json": legacy_blocknote_json,
                "materialized_text": materialized_text,
                "name": name,
                "project_id": project_id,
                "settings_json": settings_json,
                "source_document_id": source_document_id,
                "source_document_version_id": source_document_version_id,
                "updated_at": updated_at,
            }
        )
        if blob_etag is not UNSET:
            field_dict["blob_etag"] = blob_etag
        if blob_key is not UNSET:
            field_dict["blob_key"] = blob_key
        if format_ is not UNSET:
            field_dict["format"] = format_
        if project_branch_id is not UNSET:
            field_dict["project_branch_id"] = project_branch_id
        if size_bytes is not UNSET:
            field_dict["size_bytes"] = size_bytes

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.document_workspace_read_legacy_blocknote_json import DocumentWorkspaceReadLegacyBlocknoteJson  # noqa: PLC0415
        from ..models.document_workspace_read_settings_json import DocumentWorkspaceReadSettingsJson  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_archived_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                archived_at_type_0 = datetime.datetime.fromisoformat(data)

                return archived_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        archived_at = _parse_archived_at(d.pop("archived_at"))

        content_format = DocumentWorkspaceReadContentFormat(d.pop("content_format"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_created_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_by_type_0 = UUID(data)

                return created_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        created_by = _parse_created_by(d.pop("created_by"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        id = UUID(d.pop("id"))

        legacy_blocknote_json = DocumentWorkspaceReadLegacyBlocknoteJson.from_dict(d.pop("legacy_blocknote_json"))

        materialized_text = d.pop("materialized_text")

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        settings_json = DocumentWorkspaceReadSettingsJson.from_dict(d.pop("settings_json"))

        def _parse_source_document_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_document_id_type_0 = UUID(data)

                return source_document_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        source_document_id = _parse_source_document_id(d.pop("source_document_id"))

        def _parse_source_document_version_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                source_document_version_id_type_0 = UUID(data)

                return source_document_version_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        source_document_version_id = _parse_source_document_version_id(d.pop("source_document_version_id"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_blob_etag(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        blob_etag = _parse_blob_etag(d.pop("blob_etag", UNSET))

        def _parse_blob_key(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        blob_key = _parse_blob_key(d.pop("blob_key", UNSET))

        def _parse_format_(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        format_ = _parse_format_(d.pop("format", UNSET))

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

        def _parse_size_bytes(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        size_bytes = _parse_size_bytes(d.pop("size_bytes", UNSET))

        document_workspace_read = cls(
            archived_at=archived_at,
            content_format=content_format,
            created_at=created_at,
            created_by=created_by,
            description=description,
            id=id,
            legacy_blocknote_json=legacy_blocknote_json,
            materialized_text=materialized_text,
            name=name,
            project_id=project_id,
            settings_json=settings_json,
            source_document_id=source_document_id,
            source_document_version_id=source_document_version_id,
            updated_at=updated_at,
            blob_etag=blob_etag,
            blob_key=blob_key,
            format_=format_,
            project_branch_id=project_branch_id,
            size_bytes=size_bytes,
        )

        document_workspace_read.additional_properties = d
        return document_workspace_read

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
