from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.spot_check_record_line_change_type_0 import SpotCheckRecordLineChangeType0

T = TypeVar("T", bound="SpotCheckRecordLine")


@_attrs_define
class SpotCheckRecordLine:
    """Whether the person opens this record after the change, and why.

    Attributes:
        can_open (bool):
        change (None | SpotCheckRecordLineChangeType0):
        group (str):
        id (str):
        name (str):
        reason (str):
    """

    can_open: bool
    change: None | SpotCheckRecordLineChangeType0
    group: str
    id: str
    name: str
    reason: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        can_open = self.can_open

        change: None | str
        if isinstance(self.change, SpotCheckRecordLineChangeType0):
            change = self.change.value
        else:
            change = self.change

        group = self.group

        id = self.id

        name = self.name

        reason = self.reason

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "can_open": can_open,
                "change": change,
                "group": group,
                "id": id,
                "name": name,
                "reason": reason,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        can_open = d.pop("can_open")

        def _parse_change(data: object) -> None | SpotCheckRecordLineChangeType0:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                change_type_0 = SpotCheckRecordLineChangeType0(data)

                return change_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | SpotCheckRecordLineChangeType0, data)

        change = _parse_change(d.pop("change"))

        group = d.pop("group")

        id = d.pop("id")

        name = d.pop("name")

        reason = d.pop("reason")

        spot_check_record_line = cls(
            can_open=can_open,
            change=change,
            group=group,
            id=id,
            name=name,
            reason=reason,
        )

        spot_check_record_line.additional_properties = d
        return spot_check_record_line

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
