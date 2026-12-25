from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="TimeseriesTransitionPair")


@_attrs_define
class TimeseriesTransitionPair:
    """Entity outcomes between two consecutive requested windows.

    Attributes:
        arrived (int): In the later window only.
        departed (int): In the earlier window only.
        from_ (str): Earlier window key.
        moved (int):
        stayed (int):
        to (str): Later window key.
        unsequenced (int): In both windows, but the bounds do not order the two memberships.
    """

    arrived: int
    departed: int
    from_: str
    moved: int
    stayed: int
    to: str
    unsequenced: int
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        arrived = self.arrived

        departed = self.departed

        from_ = self.from_

        moved = self.moved

        stayed = self.stayed

        to = self.to

        unsequenced = self.unsequenced

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "arrived": arrived,
                "departed": departed,
                "from": from_,
                "moved": moved,
                "stayed": stayed,
                "to": to,
                "unsequenced": unsequenced,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        arrived = d.pop("arrived")

        departed = d.pop("departed")

        from_ = d.pop("from")

        moved = d.pop("moved")

        stayed = d.pop("stayed")

        to = d.pop("to")

        unsequenced = d.pop("unsequenced")

        timeseries_transition_pair = cls(
            arrived=arrived,
            departed=departed,
            from_=from_,
            moved=moved,
            stayed=stayed,
            to=to,
            unsequenced=unsequenced,
        )

        timeseries_transition_pair.additional_properties = d
        return timeseries_transition_pair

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
