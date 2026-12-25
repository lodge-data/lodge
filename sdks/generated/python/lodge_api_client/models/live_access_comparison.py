from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="LiveAccessComparison")


@_attrs_define
class LiveAccessComparison:
    """
    Attributes:
        change_set_id (str):
        mismatches (int):
    """

    change_set_id: str
    mismatches: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        change_set_id = self.change_set_id

        mismatches = self.mismatches

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "change_set_id": change_set_id,
                "mismatches": mismatches,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        change_set_id = d.pop("change_set_id")

        mismatches = d.pop("mismatches")

        live_access_comparison = cls(
            change_set_id=change_set_id,
            mismatches=mismatches,
        )

        live_access_comparison.additional_properties = d
        return live_access_comparison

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
