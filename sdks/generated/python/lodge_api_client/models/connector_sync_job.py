from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ConnectorSyncJob")


@_attrs_define
class ConnectorSyncJob:
    """
    Attributes:
        completed_at (datetime.datetime | None):
        duration_seconds (float | None):
        error_message (None | str):
        failed_files (int):
        job_id (UUID):
        processed_files (int):
        skipped_files (int):
        started_at (datetime.datetime | None):
        status (str):
        total_files (int):
        error_code (None | str | Unset):
    """

    completed_at: datetime.datetime | None
    duration_seconds: float | None
    error_message: None | str
    failed_files: int
    job_id: UUID
    processed_files: int
    skipped_files: int
    started_at: datetime.datetime | None
    status: str
    total_files: int
    error_code: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        completed_at: None | str
        if isinstance(self.completed_at, datetime.datetime):
            completed_at = self.completed_at.isoformat()
        else:
            completed_at = self.completed_at

        duration_seconds: float | None
        duration_seconds = self.duration_seconds

        error_message: None | str
        error_message = self.error_message

        failed_files = self.failed_files

        job_id = str(self.job_id)

        processed_files = self.processed_files

        skipped_files = self.skipped_files

        started_at: None | str
        if isinstance(self.started_at, datetime.datetime):
            started_at = self.started_at.isoformat()
        else:
            started_at = self.started_at

        status = self.status

        total_files = self.total_files

        error_code: None | str | Unset
        if isinstance(self.error_code, Unset):
            error_code = UNSET
        else:
            error_code = self.error_code

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "completed_at": completed_at,
                "duration_seconds": duration_seconds,
                "error_message": error_message,
                "failed_files": failed_files,
                "job_id": job_id,
                "processed_files": processed_files,
                "skipped_files": skipped_files,
                "started_at": started_at,
                "status": status,
                "total_files": total_files,
            }
        )
        if error_code is not UNSET:
            field_dict["error_code"] = error_code

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_completed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                completed_at_type_0 = datetime.datetime.fromisoformat(data)

                return completed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        completed_at = _parse_completed_at(d.pop("completed_at"))

        def _parse_duration_seconds(data: object) -> float | None:
            if data is None:
                return data
            return cast(float | None, data)

        duration_seconds = _parse_duration_seconds(d.pop("duration_seconds"))

        def _parse_error_message(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error_message = _parse_error_message(d.pop("error_message"))

        failed_files = d.pop("failed_files")

        job_id = UUID(d.pop("job_id"))

        processed_files = d.pop("processed_files")

        skipped_files = d.pop("skipped_files")

        def _parse_started_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                started_at_type_0 = datetime.datetime.fromisoformat(data)

                return started_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        started_at = _parse_started_at(d.pop("started_at"))

        status = d.pop("status")

        total_files = d.pop("total_files")

        def _parse_error_code(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error_code = _parse_error_code(d.pop("error_code", UNSET))

        connector_sync_job = cls(
            completed_at=completed_at,
            duration_seconds=duration_seconds,
            error_message=error_message,
            failed_files=failed_files,
            job_id=job_id,
            processed_files=processed_files,
            skipped_files=skipped_files,
            started_at=started_at,
            status=status,
            total_files=total_files,
            error_code=error_code,
        )

        connector_sync_job.additional_properties = d
        return connector_sync_job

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
