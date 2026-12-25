from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.access_checked_record import AccessCheckedRecord
    from ..models.spot_check_person_line import SpotCheckPersonLine


T = TypeVar("T", bound="RecordSpotCheck")


@_attrs_define
class RecordSpotCheck:
    """Who sees one record after a drafted change.

    Attributes:
        people (list[SpotCheckPersonLine]):
        record (AccessCheckedRecord):
    """

    people: list[SpotCheckPersonLine]
    record: AccessCheckedRecord
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        people = []
        for people_item_data in self.people:
            people_item = people_item_data.to_dict()
            people.append(people_item)

        record = self.record.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "people": people,
                "record": record,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_checked_record import AccessCheckedRecord  # noqa: PLC0415
        from ..models.spot_check_person_line import SpotCheckPersonLine  # noqa: PLC0415

        d = dict(src_dict)
        people = []
        _people = d.pop("people")
        for people_item_data in _people:
            people_item = SpotCheckPersonLine.from_dict(people_item_data)

            people.append(people_item)

        record = AccessCheckedRecord.from_dict(d.pop("record"))

        record_spot_check = cls(
            people=people,
            record=record,
        )

        record_spot_check.additional_properties = d
        return record_spot_check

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
