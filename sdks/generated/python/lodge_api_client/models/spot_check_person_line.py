from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.spot_check_person_line_change_type_0 import SpotCheckPersonLineChangeType0

T = TypeVar("T", bound="SpotCheckPersonLine")


@_attrs_define
class SpotCheckPersonLine:
    """Whether this person opens the record after the change, and why.

    Attributes:
        can_open (bool):
        change (None | SpotCheckPersonLineChangeType0):
        name (str):
        reason (str):
        ref (str):
        role (None | str):
    """

    can_open: bool
    change: None | SpotCheckPersonLineChangeType0
    name: str
    reason: str
    ref: str
    role: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        can_open = self.can_open

        change: None | str
        if isinstance(self.change, SpotCheckPersonLineChangeType0):
            change = self.change.value
        else:
            change = self.change

        name = self.name

        reason = self.reason

        ref = self.ref

        role: None | str
        role = self.role

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "can_open": can_open,
                "change": change,
                "name": name,
                "reason": reason,
                "ref": ref,
                "role": role,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        can_open = d.pop("can_open")

        def _parse_change(data: object) -> None | SpotCheckPersonLineChangeType0:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                change_type_0 = SpotCheckPersonLineChangeType0(data)

                return change_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | SpotCheckPersonLineChangeType0, data)

        change = _parse_change(d.pop("change"))

        name = d.pop("name")

        reason = d.pop("reason")

        ref = d.pop("ref")

        def _parse_role(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        role = _parse_role(d.pop("role"))

        spot_check_person_line = cls(
            can_open=can_open,
            change=change,
            name=name,
            reason=reason,
            ref=ref,
            role=role,
        )

        spot_check_person_line.additional_properties = d
        return spot_check_person_line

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
