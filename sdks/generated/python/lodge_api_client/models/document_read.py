from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.document_read_extra_metadata_type_0 import DocumentReadExtraMetadataType0


T = TypeVar("T", bound="DocumentRead")


@_attrs_define
class DocumentRead:
    """
    Attributes:
        chunk_count (int):
        id (UUID):
        mime_type (str):
        project_id (None | UUID):
        source_path (str):
        title (str):
        archived_at (datetime.datetime | None | Unset):
        connector_config_id (None | Unset | UUID):
        deleted_at (datetime.datetime | None | Unset):
        extra_metadata (DocumentReadExtraMetadataType0 | None | Unset):
        has_original_blob (bool | Unset):  Default: False.
        kind (str | Unset):  Default: 'text'.
        processing_status (str | Unset):  Default: 'pending'.
        project_branch_id (None | Unset | UUID):
    """

    chunk_count: int
    id: UUID
    mime_type: str
    project_id: None | UUID
    source_path: str
    title: str
    archived_at: datetime.datetime | None | Unset = UNSET
    connector_config_id: None | Unset | UUID = UNSET
    deleted_at: datetime.datetime | None | Unset = UNSET
    extra_metadata: DocumentReadExtraMetadataType0 | None | Unset = UNSET
    has_original_blob: bool | Unset = False
    kind: str | Unset = "text"
    processing_status: str | Unset = "pending"
    project_branch_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.document_read_extra_metadata_type_0 import DocumentReadExtraMetadataType0  # noqa: PLC0415

        chunk_count = self.chunk_count

        id = str(self.id)

        mime_type = self.mime_type

        project_id: None | str
        if isinstance(self.project_id, UUID):
            project_id = str(self.project_id)
        else:
            project_id = self.project_id

        source_path = self.source_path

        title = self.title

        archived_at: None | str | Unset
        if isinstance(self.archived_at, Unset):
            archived_at = UNSET
        elif isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        connector_config_id: None | str | Unset
        if isinstance(self.connector_config_id, Unset):
            connector_config_id = UNSET
        elif isinstance(self.connector_config_id, UUID):
            connector_config_id = str(self.connector_config_id)
        else:
            connector_config_id = self.connector_config_id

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
        elif isinstance(self.extra_metadata, DocumentReadExtraMetadataType0):
            extra_metadata = self.extra_metadata.to_dict()
        else:
            extra_metadata = self.extra_metadata

        has_original_blob = self.has_original_blob

        kind = self.kind

        processing_status = self.processing_status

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
                "chunk_count": chunk_count,
                "id": id,
                "mime_type": mime_type,
                "project_id": project_id,
                "source_path": source_path,
                "title": title,
            }
        )
        if archived_at is not UNSET:
            field_dict["archived_at"] = archived_at
        if connector_config_id is not UNSET:
            field_dict["connector_config_id"] = connector_config_id
        if deleted_at is not UNSET:
            field_dict["deleted_at"] = deleted_at
        if extra_metadata is not UNSET:
            field_dict["extra_metadata"] = extra_metadata
        if has_original_blob is not UNSET:
            field_dict["has_original_blob"] = has_original_blob
        if kind is not UNSET:
            field_dict["kind"] = kind
        if processing_status is not UNSET:
            field_dict["processing_status"] = processing_status
        if project_branch_id is not UNSET:
            field_dict["project_branch_id"] = project_branch_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.document_read_extra_metadata_type_0 import DocumentReadExtraMetadataType0  # noqa: PLC0415

        d = dict(src_dict)
        chunk_count = d.pop("chunk_count")

        id = UUID(d.pop("id"))

        mime_type = d.pop("mime_type")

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

        source_path = d.pop("source_path")

        title = d.pop("title")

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

        def _parse_connector_config_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                connector_config_id_type_0 = UUID(data)

                return connector_config_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        connector_config_id = _parse_connector_config_id(d.pop("connector_config_id", UNSET))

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

        def _parse_extra_metadata(data: object) -> DocumentReadExtraMetadataType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                extra_metadata_type_0 = DocumentReadExtraMetadataType0.from_dict(data)

                return extra_metadata_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(DocumentReadExtraMetadataType0 | None | Unset, data)

        extra_metadata = _parse_extra_metadata(d.pop("extra_metadata", UNSET))

        has_original_blob = d.pop("has_original_blob", UNSET)

        kind = d.pop("kind", UNSET)

        processing_status = d.pop("processing_status", UNSET)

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

        document_read = cls(
            chunk_count=chunk_count,
            id=id,
            mime_type=mime_type,
            project_id=project_id,
            source_path=source_path,
            title=title,
            archived_at=archived_at,
            connector_config_id=connector_config_id,
            deleted_at=deleted_at,
            extra_metadata=extra_metadata,
            has_original_blob=has_original_blob,
            kind=kind,
            processing_status=processing_status,
            project_branch_id=project_branch_id,
        )

        document_read.additional_properties = d
        return document_read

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
