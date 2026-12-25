from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.setup_step_key import SetupStepKey
from ..models.setup_step_status import SetupStepStatus

T = TypeVar("T", bound="SetupStep")


@_attrs_define
class SetupStep:
    """
    Attributes:
        detail (None | str):
        key (SetupStepKey):
        status (SetupStepStatus):
    """

    detail: None | str
    key: SetupStepKey
    status: SetupStepStatus
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        detail: None | str
        detail = self.detail

        key = self.key.value

        status = self.status.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "detail": detail,
                "key": key,
                "status": status,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_detail(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        detail = _parse_detail(d.pop("detail"))

        key = SetupStepKey(d.pop("key"))

        status = SetupStepStatus(d.pop("status"))

        setup_step = cls(
            detail=detail,
            key=key,
            status=status,
        )

        setup_step.additional_properties = d
        return setup_step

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
