from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.upload_session_read_completed_file_type_0 import UploadSessionReadCompletedFileType0


T = TypeVar("T", bound="UploadSessionRead")


@_attrs_define
class UploadSessionRead:
    """An upload's durable progress cursor.

    ``next_chunk_index`` and ``received_bytes`` are what a client resumes
    from: after any ambiguous failure it re-reads this and continues,
    rather than guessing whether the server kept the last chunk.

        Attributes:
            chunk_bytes (int):
            content_type (str):
            filename (str):
            id (UUID):
            next_chunk_index (int):
            received_bytes (int):
            size_bytes (int):
            status (str):
            completed_file (None | Unset | UploadSessionReadCompletedFileType0):
            created_at (datetime.datetime | None | Unset):
            error_message (None | str | Unset):
            expires_at (datetime.datetime | None | Unset):
            file_id (None | Unset | UUID):
            phase (None | str | Unset):
            processed_bytes (int | Unset):  Default: 0.
    """

    chunk_bytes: int
    content_type: str
    filename: str
    id: UUID
    next_chunk_index: int
    received_bytes: int
    size_bytes: int
    status: str
    completed_file: None | Unset | UploadSessionReadCompletedFileType0 = UNSET
    created_at: datetime.datetime | None | Unset = UNSET
    error_message: None | str | Unset = UNSET
    expires_at: datetime.datetime | None | Unset = UNSET
    file_id: None | Unset | UUID = UNSET
    phase: None | str | Unset = UNSET
    processed_bytes: int | Unset = 0
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.upload_session_read_completed_file_type_0 import UploadSessionReadCompletedFileType0  # noqa: PLC0415

        chunk_bytes = self.chunk_bytes

        content_type = self.content_type

        filename = self.filename

        id = str(self.id)

        next_chunk_index = self.next_chunk_index

        received_bytes = self.received_bytes

        size_bytes = self.size_bytes

        status = self.status

        completed_file: dict[str, Any] | None | Unset
        if isinstance(self.completed_file, Unset):
            completed_file = UNSET
        elif isinstance(self.completed_file, UploadSessionReadCompletedFileType0):
            completed_file = self.completed_file.to_dict()
        else:
            completed_file = self.completed_file

        created_at: None | str | Unset
        if isinstance(self.created_at, Unset):
            created_at = UNSET
        elif isinstance(self.created_at, datetime.datetime):
            created_at = self.created_at.isoformat()
        else:
            created_at = self.created_at

        error_message: None | str | Unset
        if isinstance(self.error_message, Unset):
            error_message = UNSET
        else:
            error_message = self.error_message

        expires_at: None | str | Unset
        if isinstance(self.expires_at, Unset):
            expires_at = UNSET
        elif isinstance(self.expires_at, datetime.datetime):
            expires_at = self.expires_at.isoformat()
        else:
            expires_at = self.expires_at

        file_id: None | str | Unset
        if isinstance(self.file_id, Unset):
            file_id = UNSET
        elif isinstance(self.file_id, UUID):
            file_id = str(self.file_id)
        else:
            file_id = self.file_id

        phase: None | str | Unset
        if isinstance(self.phase, Unset):
            phase = UNSET
        else:
            phase = self.phase

        processed_bytes = self.processed_bytes

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "chunk_bytes": chunk_bytes,
                "content_type": content_type,
                "filename": filename,
                "id": id,
                "next_chunk_index": next_chunk_index,
                "received_bytes": received_bytes,
                "size_bytes": size_bytes,
                "status": status,
            }
        )
        if completed_file is not UNSET:
            field_dict["completed_file"] = completed_file
        if created_at is not UNSET:
            field_dict["created_at"] = created_at
        if error_message is not UNSET:
            field_dict["error_message"] = error_message
        if expires_at is not UNSET:
            field_dict["expires_at"] = expires_at
        if file_id is not UNSET:
            field_dict["file_id"] = file_id
        if phase is not UNSET:
            field_dict["phase"] = phase
        if processed_bytes is not UNSET:
            field_dict["processed_bytes"] = processed_bytes

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.upload_session_read_completed_file_type_0 import UploadSessionReadCompletedFileType0  # noqa: PLC0415

        d = dict(src_dict)
        chunk_bytes = d.pop("chunk_bytes")

        content_type = d.pop("content_type")

        filename = d.pop("filename")

        id = UUID(d.pop("id"))

        next_chunk_index = d.pop("next_chunk_index")

        received_bytes = d.pop("received_bytes")

        size_bytes = d.pop("size_bytes")

        status = d.pop("status")

        def _parse_completed_file(data: object) -> None | Unset | UploadSessionReadCompletedFileType0:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                completed_file_type_0 = UploadSessionReadCompletedFileType0.from_dict(data)

                return completed_file_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UploadSessionReadCompletedFileType0, data)

        completed_file = _parse_completed_file(d.pop("completed_file", UNSET))

        def _parse_created_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_at_type_0 = datetime.datetime.fromisoformat(data)

                return created_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        created_at = _parse_created_at(d.pop("created_at", UNSET))

        def _parse_error_message(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error_message = _parse_error_message(d.pop("error_message", UNSET))

        def _parse_expires_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                expires_at_type_0 = datetime.datetime.fromisoformat(data)

                return expires_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        expires_at = _parse_expires_at(d.pop("expires_at", UNSET))

        def _parse_file_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                file_id_type_0 = UUID(data)

                return file_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        file_id = _parse_file_id(d.pop("file_id", UNSET))

        def _parse_phase(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        phase = _parse_phase(d.pop("phase", UNSET))

        processed_bytes = d.pop("processed_bytes", UNSET)

        upload_session_read = cls(
            chunk_bytes=chunk_bytes,
            content_type=content_type,
            filename=filename,
            id=id,
            next_chunk_index=next_chunk_index,
            received_bytes=received_bytes,
            size_bytes=size_bytes,
            status=status,
            completed_file=completed_file,
            created_at=created_at,
            error_message=error_message,
            expires_at=expires_at,
            file_id=file_id,
            phase=phase,
            processed_bytes=processed_bytes,
        )

        upload_session_read.additional_properties = d
        return upload_session_read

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
