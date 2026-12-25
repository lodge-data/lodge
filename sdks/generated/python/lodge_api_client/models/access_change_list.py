from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.access_change import AccessChange


T = TypeVar("T", bound="AccessChangeList")


@_attrs_define
class AccessChangeList:
    """
    Attributes:
        change_sets (list[AccessChange]):
    """

    change_sets: list[AccessChange]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        change_sets = []
        for change_sets_item_data in self.change_sets:
            change_sets_item = change_sets_item_data.to_dict()
            change_sets.append(change_sets_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "change_sets": change_sets,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.access_change import AccessChange  # noqa: PLC0415

        d = dict(src_dict)
        change_sets = []
        _change_sets = d.pop("change_sets")
        for change_sets_item_data in _change_sets:
            change_sets_item = AccessChange.from_dict(change_sets_item_data)

            change_sets.append(change_sets_item)

        access_change_list = cls(
            change_sets=change_sets,
        )

        access_change_list.additional_properties = d
        return access_change_list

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
