from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.spot_check_person import SpotCheckPerson
    from ..models.spot_check_record_line import SpotCheckRecordLine


T = TypeVar("T", bound="PersonSpotCheck")


@_attrs_define
class PersonSpotCheck:
    """The records one person sees after a drafted change, changes first.

    Attributes:
        person (SpotCheckPerson):
        records (list[SpotCheckRecordLine]):
        total (int):
    """

    person: SpotCheckPerson
    records: list[SpotCheckRecordLine]
    total: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        person = self.person.to_dict()

        records = []
        for records_item_data in self.records:
            records_item = records_item_data.to_dict()
            records.append(records_item)

        total = self.total

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "person": person,
                "records": records,
                "total": total,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.spot_check_person import SpotCheckPerson  # noqa: PLC0415
        from ..models.spot_check_record_line import SpotCheckRecordLine  # noqa: PLC0415

        d = dict(src_dict)
        person = SpotCheckPerson.from_dict(d.pop("person"))

        records = []
        _records = d.pop("records")
        for records_item_data in _records:
            records_item = SpotCheckRecordLine.from_dict(records_item_data)

            records.append(records_item)

        total = d.pop("total")

        person_spot_check = cls(
            person=person,
            records=records,
            total=total,
        )

        person_spot_check.additional_properties = d
        return person_spot_check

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
