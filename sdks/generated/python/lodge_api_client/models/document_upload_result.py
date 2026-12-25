from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="DocumentUploadResult")


@_attrs_define
class DocumentUploadResult:
    """Outcome of one upload, whether processed inline or deferred to a worker.

    Attributes:
        asset_kind (str):
        chunk_count (int):
        document_id (None | UUID):
        error (None | str):
        file_id (None | UUID):
        filename (str):
        job_id (None | UUID): Worker job processing a deferred upload; null when handled inline.
        status (str): Processing state, for example "processed", "skipped", "failed", or "pending".
    """

    asset_kind: str
    chunk_count: int
    document_id: None | UUID
    error: None | str
    file_id: None | UUID
    filename: str
    job_id: None | UUID
    status: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        asset_kind = self.asset_kind

        chunk_count = self.chunk_count

        document_id: None | str
        if isinstance(self.document_id, UUID):
            document_id = str(self.document_id)
        else:
            document_id = self.document_id

        error: None | str
        error = self.error

        file_id: None | str
        if isinstance(self.file_id, UUID):
            file_id = str(self.file_id)
        else:
            file_id = self.file_id

        filename = self.filename

        job_id: None | str
        if isinstance(self.job_id, UUID):
            job_id = str(self.job_id)
        else:
            job_id = self.job_id

        status = self.status

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "asset_kind": asset_kind,
                "chunk_count": chunk_count,
                "document_id": document_id,
                "error": error,
                "file_id": file_id,
                "filename": filename,
                "job_id": job_id,
                "status": status,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        asset_kind = d.pop("asset_kind")

        chunk_count = d.pop("chunk_count")

        def _parse_document_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                document_id_type_0 = UUID(data)

                return document_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        document_id = _parse_document_id(d.pop("document_id"))

        def _parse_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error = _parse_error(d.pop("error"))

        def _parse_file_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                file_id_type_0 = UUID(data)

                return file_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        file_id = _parse_file_id(d.pop("file_id"))

        filename = d.pop("filename")

        def _parse_job_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                job_id_type_0 = UUID(data)

                return job_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        job_id = _parse_job_id(d.pop("job_id"))

        status = d.pop("status")

        document_upload_result = cls(
            asset_kind=asset_kind,
            chunk_count=chunk_count,
            document_id=document_id,
            error=error,
            file_id=file_id,
            filename=filename,
            job_id=job_id,
            status=status,
        )

        document_upload_result.additional_properties = d
        return document_upload_result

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
