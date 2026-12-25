from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.dependency_change_item_status import DependencyChangeItemStatus

T = TypeVar("T", bound="DependencyChangeItem")


@_attrs_define
class DependencyChangeItem:
    """
    Attributes:
        base (None | str):
        name (str):
        ours (None | str):
        result (None | str):
        status (DependencyChangeItemStatus):
        theirs (None | str):
    """

    base: None | str
    name: str
    ours: None | str
    result: None | str
    status: DependencyChangeItemStatus
    theirs: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        base: None | str
        base = self.base

        name = self.name

        ours: None | str
        ours = self.ours

        result: None | str
        result = self.result

        status = self.status.value

        theirs: None | str
        theirs = self.theirs

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "base": base,
                "name": name,
                "ours": ours,
                "result": result,
                "status": status,
                "theirs": theirs,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_base(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        base = _parse_base(d.pop("base"))

        name = d.pop("name")

        def _parse_ours(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        ours = _parse_ours(d.pop("ours"))

        def _parse_result(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        result = _parse_result(d.pop("result"))

        status = DependencyChangeItemStatus(d.pop("status"))

        def _parse_theirs(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        theirs = _parse_theirs(d.pop("theirs"))

        dependency_change_item = cls(
            base=base,
            name=name,
            ours=ours,
            result=result,
            status=status,
            theirs=theirs,
        )

        dependency_change_item.additional_properties = d
        return dependency_change_item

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
