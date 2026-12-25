from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="WritebackTarget")


@_attrs_define
class WritebackTarget:
    """
    Attributes:
        column (str):
        column_label (str):
        datatable_id (UUID):
        place (str):
    """

    column: str
    column_label: str
    datatable_id: UUID
    place: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        column = self.column

        column_label = self.column_label

        datatable_id = str(self.datatable_id)

        place = self.place

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "column": column,
                "column_label": column_label,
                "datatable_id": datatable_id,
                "place": place,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        column = d.pop("column")

        column_label = d.pop("column_label")

        datatable_id = UUID(d.pop("datatable_id"))

        place = d.pop("place")

        writeback_target = cls(
            column=column,
            column_label=column_label,
            datatable_id=datatable_id,
            place=place,
        )

        writeback_target.additional_properties = d
        return writeback_target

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
