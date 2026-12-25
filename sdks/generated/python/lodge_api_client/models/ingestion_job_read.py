from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.ingestion_job_read_result_details_type_0 import IngestionJobReadResultDetailsType0


T = TypeVar("T", bound="IngestionJobRead")


@_attrs_define
class IngestionJobRead:
    """
    Attributes:
        created_at (datetime.datetime):
        failed_files (int):
        id (UUID):
        job_type (str):
        processed_files (int):
        project_id (UUID):
        skipped_files (int):
        started_by (UUID):
        status (str):
        total_files (int):
        updated_at (datetime.datetime):
        completed_at (datetime.datetime | None | Unset):
        connector_id (None | Unset | UUID):
        error_code (None | str | Unset):
        error_message (None | str | Unset):
        result_details (IngestionJobReadResultDetailsType0 | None | Unset):
        started_at (datetime.datetime | None | Unset):
    """

    created_at: datetime.datetime
    failed_files: int
    id: UUID
    job_type: str
    processed_files: int
    project_id: UUID
    skipped_files: int
    started_by: UUID
    status: str
    total_files: int
    updated_at: datetime.datetime
    completed_at: datetime.datetime | None | Unset = UNSET
    connector_id: None | Unset | UUID = UNSET
    error_code: None | str | Unset = UNSET
    error_message: None | str | Unset = UNSET
    result_details: IngestionJobReadResultDetailsType0 | None | Unset = UNSET
    started_at: datetime.datetime | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.ingestion_job_read_result_details_type_0 import IngestionJobReadResultDetailsType0  # noqa: PLC0415

        created_at = self.created_at.isoformat()

        failed_files = self.failed_files

        id = str(self.id)

        job_type = self.job_type

        processed_files = self.processed_files

        project_id = str(self.project_id)

        skipped_files = self.skipped_files

        started_by = str(self.started_by)

        status = self.status

        total_files = self.total_files

        updated_at = self.updated_at.isoformat()

        completed_at: None | str | Unset
        if isinstance(self.completed_at, Unset):
            completed_at = UNSET
        elif isinstance(self.completed_at, datetime.datetime):
            completed_at = self.completed_at.isoformat()
        else:
            completed_at = self.completed_at

        connector_id: None | str | Unset
        if isinstance(self.connector_id, Unset):
            connector_id = UNSET
        elif isinstance(self.connector_id, UUID):
            connector_id = str(self.connector_id)
        else:
            connector_id = self.connector_id

        error_code: None | str | Unset
        if isinstance(self.error_code, Unset):
            error_code = UNSET
        else:
            error_code = self.error_code

        error_message: None | str | Unset
        if isinstance(self.error_message, Unset):
            error_message = UNSET
        else:
            error_message = self.error_message

        result_details: dict[str, Any] | None | Unset
        if isinstance(self.result_details, Unset):
            result_details = UNSET
        elif isinstance(self.result_details, IngestionJobReadResultDetailsType0):
            result_details = self.result_details.to_dict()
        else:
            result_details = self.result_details

        started_at: None | str | Unset
        if isinstance(self.started_at, Unset):
            started_at = UNSET
        elif isinstance(self.started_at, datetime.datetime):
            started_at = self.started_at.isoformat()
        else:
            started_at = self.started_at

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "created_at": created_at,
                "failed_files": failed_files,
                "id": id,
                "job_type": job_type,
                "processed_files": processed_files,
                "project_id": project_id,
                "skipped_files": skipped_files,
                "started_by": started_by,
                "status": status,
                "total_files": total_files,
                "updated_at": updated_at,
            }
        )
        if completed_at is not UNSET:
            field_dict["completed_at"] = completed_at
        if connector_id is not UNSET:
            field_dict["connector_id"] = connector_id
        if error_code is not UNSET:
            field_dict["error_code"] = error_code
        if error_message is not UNSET:
            field_dict["error_message"] = error_message
        if result_details is not UNSET:
            field_dict["result_details"] = result_details
        if started_at is not UNSET:
            field_dict["started_at"] = started_at

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.ingestion_job_read_result_details_type_0 import IngestionJobReadResultDetailsType0  # noqa: PLC0415

        d = dict(src_dict)
        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        failed_files = d.pop("failed_files")

        id = UUID(d.pop("id"))

        job_type = d.pop("job_type")

        processed_files = d.pop("processed_files")

        project_id = UUID(d.pop("project_id"))

        skipped_files = d.pop("skipped_files")

        started_by = UUID(d.pop("started_by"))

        status = d.pop("status")

        total_files = d.pop("total_files")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_completed_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                completed_at_type_0 = datetime.datetime.fromisoformat(data)

                return completed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        completed_at = _parse_completed_at(d.pop("completed_at", UNSET))

        def _parse_connector_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                connector_id_type_0 = UUID(data)

                return connector_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        connector_id = _parse_connector_id(d.pop("connector_id", UNSET))

        def _parse_error_code(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error_code = _parse_error_code(d.pop("error_code", UNSET))

        def _parse_error_message(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error_message = _parse_error_message(d.pop("error_message", UNSET))

        def _parse_result_details(data: object) -> IngestionJobReadResultDetailsType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                result_details_type_0 = IngestionJobReadResultDetailsType0.from_dict(data)

                return result_details_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(IngestionJobReadResultDetailsType0 | None | Unset, data)

        result_details = _parse_result_details(d.pop("result_details", UNSET))

        def _parse_started_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                started_at_type_0 = datetime.datetime.fromisoformat(data)

                return started_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        started_at = _parse_started_at(d.pop("started_at", UNSET))

        ingestion_job_read = cls(
            created_at=created_at,
            failed_files=failed_files,
            id=id,
            job_type=job_type,
            processed_files=processed_files,
            project_id=project_id,
            skipped_files=skipped_files,
            started_by=started_by,
            status=status,
            total_files=total_files,
            updated_at=updated_at,
            completed_at=completed_at,
            connector_id=connector_id,
            error_code=error_code,
            error_message=error_message,
            result_details=result_details,
            started_at=started_at,
        )

        ingestion_job_read.additional_properties = d
        return ingestion_job_read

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
