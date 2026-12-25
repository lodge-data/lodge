from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.connection_setup_item_status import ConnectionSetupItemStatus
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.connection_setup_input import ConnectionSetupInput


T = TypeVar("T", bound="ConnectionSetupItem")


@_attrs_define
class ConnectionSetupItem:
    """One thing the provider still needs from Lodge, or already has.

    Attributes:
        can_apply (bool): Whether Lodge can finish this item itself.
        instructions (str):
        key (str):
        label (str):
        status (ConnectionSetupItemStatus):
        value (None | str): What to give the provider, such as a callback URL.
        input_ (ConnectionSetupInput | None | Unset):
        problem (None | str | Unset): Why the provider's current state could not be read.
    """

    can_apply: bool
    instructions: str
    key: str
    label: str
    status: ConnectionSetupItemStatus
    value: None | str
    input_: ConnectionSetupInput | None | Unset = UNSET
    problem: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.connection_setup_input import ConnectionSetupInput  # noqa: PLC0415

        can_apply = self.can_apply

        instructions = self.instructions

        key = self.key

        label = self.label

        status = self.status.value

        value: None | str
        value = self.value

        input_: dict[str, Any] | None | Unset
        if isinstance(self.input_, Unset):
            input_ = UNSET
        elif isinstance(self.input_, ConnectionSetupInput):
            input_ = self.input_.to_dict()
        else:
            input_ = self.input_

        problem: None | str | Unset
        if isinstance(self.problem, Unset):
            problem = UNSET
        else:
            problem = self.problem

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "can_apply": can_apply,
                "instructions": instructions,
                "key": key,
                "label": label,
                "status": status,
                "value": value,
            }
        )
        if input_ is not UNSET:
            field_dict["input"] = input_
        if problem is not UNSET:
            field_dict["problem"] = problem

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.connection_setup_input import ConnectionSetupInput  # noqa: PLC0415

        d = dict(src_dict)
        can_apply = d.pop("can_apply")

        instructions = d.pop("instructions")

        key = d.pop("key")

        label = d.pop("label")

        status = ConnectionSetupItemStatus(d.pop("status"))

        def _parse_value(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        value = _parse_value(d.pop("value"))

        def _parse_input_(data: object) -> ConnectionSetupInput | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                input_type_0 = ConnectionSetupInput.from_dict(data)

                return input_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ConnectionSetupInput | None | Unset, data)

        input_ = _parse_input_(d.pop("input", UNSET))

        def _parse_problem(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        problem = _parse_problem(d.pop("problem", UNSET))

        connection_setup_item = cls(
            can_apply=can_apply,
            instructions=instructions,
            key=key,
            label=label,
            status=status,
            value=value,
            input_=input_,
            problem=problem,
        )

        connection_setup_item.additional_properties = d
        return connection_setup_item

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
