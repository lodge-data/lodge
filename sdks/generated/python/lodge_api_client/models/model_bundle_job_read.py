from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.model_bundle_job_error import ModelBundleJobError
    from ..models.model_version_read import ModelVersionRead


T = TypeVar("T", bound="ModelBundleJobRead")


@_attrs_define
class ModelBundleJobRead:
    """A bundle job's state; poll it until ``status`` is succeeded, failed or cancelled.

    Attributes:
        bytes_done (int):
        bytes_total (int | None):
        cancel_requested (bool):
        completed_at (datetime.datetime | None):
        created_at (datetime.datetime):
        error (ModelBundleJobError | None):
        id (UUID):
        model_id (UUID):
        model_version (ModelVersionRead | None):
        operation (str):
        phase (str):
        source_revision (int | None):
        status (str):
    """

    bytes_done: int
    bytes_total: int | None
    cancel_requested: bool
    completed_at: datetime.datetime | None
    created_at: datetime.datetime
    error: ModelBundleJobError | None
    id: UUID
    model_id: UUID
    model_version: ModelVersionRead | None
    operation: str
    phase: str
    source_revision: int | None
    status: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.model_bundle_job_error import ModelBundleJobError  # noqa: PLC0415
        from ..models.model_version_read import ModelVersionRead  # noqa: PLC0415

        bytes_done = self.bytes_done

        bytes_total: int | None
        bytes_total = self.bytes_total

        cancel_requested = self.cancel_requested

        completed_at: None | str
        if isinstance(self.completed_at, datetime.datetime):
            completed_at = self.completed_at.isoformat()
        else:
            completed_at = self.completed_at

        created_at = self.created_at.isoformat()

        error: dict[str, Any] | None
        if isinstance(self.error, ModelBundleJobError):
            error = self.error.to_dict()
        else:
            error = self.error

        id = str(self.id)

        model_id = str(self.model_id)

        model_version: dict[str, Any] | None
        if isinstance(self.model_version, ModelVersionRead):
            model_version = self.model_version.to_dict()
        else:
            model_version = self.model_version

        operation = self.operation

        phase = self.phase

        source_revision: int | None
        source_revision = self.source_revision

        status = self.status

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "bytes_done": bytes_done,
                "bytes_total": bytes_total,
                "cancel_requested": cancel_requested,
                "completed_at": completed_at,
                "created_at": created_at,
                "error": error,
                "id": id,
                "model_id": model_id,
                "model_version": model_version,
                "operation": operation,
                "phase": phase,
                "source_revision": source_revision,
                "status": status,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.model_bundle_job_error import ModelBundleJobError  # noqa: PLC0415
        from ..models.model_version_read import ModelVersionRead  # noqa: PLC0415

        d = dict(src_dict)
        bytes_done = d.pop("bytes_done")

        def _parse_bytes_total(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        bytes_total = _parse_bytes_total(d.pop("bytes_total"))

        cancel_requested = d.pop("cancel_requested")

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

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_error(data: object) -> ModelBundleJobError | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                error_type_0 = ModelBundleJobError.from_dict(data)

                return error_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ModelBundleJobError | None, data)

        error = _parse_error(d.pop("error"))

        id = UUID(d.pop("id"))

        model_id = UUID(d.pop("model_id"))

        def _parse_model_version(data: object) -> ModelVersionRead | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                model_version_type_0 = ModelVersionRead.from_dict(data)

                return model_version_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ModelVersionRead | None, data)

        model_version = _parse_model_version(d.pop("model_version"))

        operation = d.pop("operation")

        phase = d.pop("phase")

        def _parse_source_revision(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        source_revision = _parse_source_revision(d.pop("source_revision"))

        status = d.pop("status")

        model_bundle_job_read = cls(
            bytes_done=bytes_done,
            bytes_total=bytes_total,
            cancel_requested=cancel_requested,
            completed_at=completed_at,
            created_at=created_at,
            error=error,
            id=id,
            model_id=model_id,
            model_version=model_version,
            operation=operation,
            phase=phase,
            source_revision=source_revision,
            status=status,
        )

        model_bundle_job_read.additional_properties = d
        return model_bundle_job_read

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
