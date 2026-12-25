from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.summary_projection_retry_detail_code import SummaryProjectionRetryDetailCode
from ..types import UNSET, Unset

T = TypeVar("T", bound="SummaryProjectionRetryDetail")


@_attrs_define
class SummaryProjectionRetryDetail:
    """
    Attributes:
        code (SummaryProjectionRetryDetailCode):
        message (str):
        retry_after_seconds (int | None | Unset): Seconds to wait before retrying; also sent as the Retry-After header.
    """

    code: SummaryProjectionRetryDetailCode
    message: str
    retry_after_seconds: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        code = self.code.value

        message = self.message

        retry_after_seconds: int | None | Unset
        if isinstance(self.retry_after_seconds, Unset):
            retry_after_seconds = UNSET
        else:
            retry_after_seconds = self.retry_after_seconds

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "code": code,
                "message": message,
            }
        )
        if retry_after_seconds is not UNSET:
            field_dict["retry_after_seconds"] = retry_after_seconds

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        code = SummaryProjectionRetryDetailCode(d.pop("code"))

        message = d.pop("message")

        def _parse_retry_after_seconds(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        retry_after_seconds = _parse_retry_after_seconds(d.pop("retry_after_seconds", UNSET))

        summary_projection_retry_detail = cls(
            code=code,
            message=message,
            retry_after_seconds=retry_after_seconds,
        )

        summary_projection_retry_detail.additional_properties = d
        return summary_projection_retry_detail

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
