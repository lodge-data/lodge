from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.live_access_result import LiveAccessResult


T = TypeVar("T", bound="WhoSeesWhatJob")


@_attrs_define
class WhoSeesWhatJob:
    """The live view's progress, and its result once it finished.

    Attributes:
        error (None | str):
        job_id (UUID):
        result (LiveAccessResult | None):
        status (str):
    """

    error: None | str
    job_id: UUID
    result: LiveAccessResult | None
    status: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.live_access_result import LiveAccessResult  # noqa: PLC0415

        error: None | str
        error = self.error

        job_id = str(self.job_id)

        result: dict[str, Any] | None
        if isinstance(self.result, LiveAccessResult):
            result = self.result.to_dict()
        else:
            result = self.result

        status = self.status

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "error": error,
                "job_id": job_id,
                "result": result,
                "status": status,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.live_access_result import LiveAccessResult  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error = _parse_error(d.pop("error"))

        job_id = UUID(d.pop("job_id"))

        def _parse_result(data: object) -> LiveAccessResult | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                result_type_0 = LiveAccessResult.from_dict(data)

                return result_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(LiveAccessResult | None, data)

        result = _parse_result(d.pop("result"))

        status = d.pop("status")

        who_sees_what_job = cls(
            error=error,
            job_id=job_id,
            result=result,
            status=status,
        )

        who_sees_what_job.additional_properties = d
        return who_sees_what_job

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
