from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AccessChangeValidation")


@_attrs_define
class AccessChangeValidation:
    """
    Attributes:
        error (None | str):
        operation (int | None): 1-based index of the operation that failed.
        valid (bool):
    """

    error: None | str
    operation: int | None
    valid: bool
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        error: None | str
        error = self.error

        operation: int | None
        operation = self.operation

        valid = self.valid

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "error": error,
                "operation": operation,
                "valid": valid,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_error(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        error = _parse_error(d.pop("error"))

        def _parse_operation(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        operation = _parse_operation(d.pop("operation"))

        valid = d.pop("valid")

        access_change_validation = cls(
            error=error,
            operation=operation,
            valid=valid,
        )

        access_change_validation.additional_properties = d
        return access_change_validation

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
