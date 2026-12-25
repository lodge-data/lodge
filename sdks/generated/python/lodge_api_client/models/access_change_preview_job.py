from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.access_change_preview import AccessChangePreview


T = TypeVar("T", bound="AccessChangePreviewJob")


@_attrs_define
class AccessChangePreviewJob:
    """
    Attributes:
        error (None | str):
        job_id (UUID):
        processed (int):
        result (AccessChangePreview | None):
        status (str):
        total (int | None):
    """

    error: None | str
    job_id: UUID
    processed: int
    result: AccessChangePreview | None
    status: str
    total: int | None
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.access_change_preview import AccessChangePreview  # noqa: PLC0415

        error: None | str
        error = self.error

        job_id = str(self.job_id)

        processed = self.processed

        result: dict[str, Any] | None
        if isinstance(self.result, AccessChangePreview):
            result = self.result.to_dict()
        else:
            result = self.result

        status = self.status

        total: int | None
        total = self.total

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "error": error,
                "job_id": job_id,
                "processed": processed,
                "result": result,
                "status": status,
                "total": total,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_change_preview import AccessChangePreview  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error = _parse_error(d.pop("error"))

        job_id = UUID(d.pop("job_id"))

        processed = d.pop("processed")

        def _parse_result(data: object) -> AccessChangePreview | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                result_type_0 = AccessChangePreview.from_dict(data)

                return result_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(AccessChangePreview | None, data)

        result = _parse_result(d.pop("result"))

        status = d.pop("status")

        def _parse_total(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        total = _parse_total(d.pop("total"))

        access_change_preview_job = cls(
            error=error,
            job_id=job_id,
            processed=processed,
            result=result,
            status=status,
            total=total,
        )

        access_change_preview_job.additional_properties = d
        return access_change_preview_job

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
