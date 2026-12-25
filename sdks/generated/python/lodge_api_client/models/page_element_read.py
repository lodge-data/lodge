from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="PageElementRead")


@_attrs_define
class PageElementRead:
    """
    Attributes:
        element_id (str):
        element_index (int):
        element_type (str):
        end_offset (int):
        start_offset (int):
    """

    element_id: str
    element_index: int
    element_type: str
    end_offset: int
    start_offset: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        element_id = self.element_id

        element_index = self.element_index

        element_type = self.element_type

        end_offset = self.end_offset

        start_offset = self.start_offset

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "element_id": element_id,
                "element_index": element_index,
                "element_type": element_type,
                "end_offset": end_offset,
                "start_offset": start_offset,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        element_id = d.pop("element_id")

        element_index = d.pop("element_index")

        element_type = d.pop("element_type")

        end_offset = d.pop("end_offset")

        start_offset = d.pop("start_offset")

        page_element_read = cls(
            element_id=element_id,
            element_index=element_index,
            element_type=element_type,
            end_offset=end_offset,
            start_offset=start_offset,
        )

        page_element_read.additional_properties = d
        return page_element_read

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
