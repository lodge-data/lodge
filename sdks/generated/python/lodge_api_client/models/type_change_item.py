from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.type_change_item_action import TypeChangeItemAction
from ..models.type_change_item_kind import TypeChangeItemKind

T = TypeVar("T", bound="TypeChangeItem")


@_attrs_define
class TypeChangeItem:
    """
    Attributes:
        action (TypeChangeItemAction): apply: the update makes this change. review: it does not; listed for you.
        kind (TypeChangeItemKind):
        socket (str): The template's type name.
        summary (str):
        target (None | str): Your type the change is about.
    """

    action: TypeChangeItemAction
    kind: TypeChangeItemKind
    socket: str
    summary: str
    target: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        action = self.action.value

        kind = self.kind.value

        socket = self.socket

        summary = self.summary

        target: None | str
        target = self.target

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "action": action,
                "kind": kind,
                "socket": socket,
                "summary": summary,
                "target": target,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        action = TypeChangeItemAction(d.pop("action"))

        kind = TypeChangeItemKind(d.pop("kind"))

        socket = d.pop("socket")

        summary = d.pop("summary")

        def _parse_target(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        target = _parse_target(d.pop("target"))

        type_change_item = cls(
            action=action,
            kind=kind,
            socket=socket,
            summary=summary,
            target=target,
        )

        type_change_item.additional_properties = d
        return type_change_item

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
