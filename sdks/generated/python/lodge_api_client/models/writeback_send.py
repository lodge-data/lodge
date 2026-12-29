from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="WritebackSend")


@_attrs_define
class WritebackSend:
    """An action the app runs that adds or changes something in another app.

    Not a field edit: a comment, a message, a new row. It has no column to trace.

        Attributes:
            action (str):
            connection_name (str):
            kind (str):
            label (str):
            operation (str):
            problem (None | str | Unset):
    """

    action: str
    connection_name: str
    kind: str
    label: str
    operation: str
    problem: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        action = self.action

        connection_name = self.connection_name

        kind = self.kind

        label = self.label

        operation = self.operation

        problem: None | str | Unset
        if isinstance(self.problem, Unset):
            problem = UNSET
        else:
            problem = self.problem

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "action": action,
                "connection_name": connection_name,
                "kind": kind,
                "label": label,
                "operation": operation,
            }
        )
        if problem is not UNSET:
            field_dict["problem"] = problem

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        action = d.pop("action")

        connection_name = d.pop("connection_name")

        kind = d.pop("kind")

        label = d.pop("label")

        operation = d.pop("operation")

        def _parse_problem(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        problem = _parse_problem(d.pop("problem", UNSET))

        writeback_send = cls(
            action=action,
            connection_name=connection_name,
            kind=kind,
            label=label,
            operation=operation,
            problem=problem,
        )

        writeback_send.additional_properties = d
        return writeback_send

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
