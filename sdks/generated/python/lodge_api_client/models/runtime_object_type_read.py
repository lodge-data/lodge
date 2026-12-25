from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.runtime_state_pill import RuntimeStatePill


T = TypeVar("T", bound="RuntimeObjectTypeRead")


@_attrs_define
class RuntimeObjectTypeRead:
    """
    Attributes:
        display_name (str):
        name (str):
        states (list[RuntimeStatePill]):
        icon (None | str | Unset):
        loaded_count (int | Unset):  Default: 0.
        open_operation_count (int | Unset):  Default: 0.
        pending_approval_count (int | Unset):  Default: 0.
    """

    display_name: str
    name: str
    states: list[RuntimeStatePill]
    icon: None | str | Unset = UNSET
    loaded_count: int | Unset = 0
    open_operation_count: int | Unset = 0
    pending_approval_count: int | Unset = 0
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        display_name = self.display_name

        name = self.name

        states = []
        for states_item_data in self.states:
            states_item = states_item_data.to_dict()
            states.append(states_item)

        icon: None | str | Unset
        if isinstance(self.icon, Unset):
            icon = UNSET
        else:
            icon = self.icon

        loaded_count = self.loaded_count

        open_operation_count = self.open_operation_count

        pending_approval_count = self.pending_approval_count

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "display_name": display_name,
                "name": name,
                "states": states,
            }
        )
        if icon is not UNSET:
            field_dict["icon"] = icon
        if loaded_count is not UNSET:
            field_dict["loaded_count"] = loaded_count
        if open_operation_count is not UNSET:
            field_dict["open_operation_count"] = open_operation_count
        if pending_approval_count is not UNSET:
            field_dict["pending_approval_count"] = pending_approval_count

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.runtime_state_pill import RuntimeStatePill  # noqa: PLC0415

        d = dict(src_dict)
        display_name = d.pop("display_name")

        name = d.pop("name")

        states = []
        _states = d.pop("states")
        for states_item_data in _states:
            states_item = RuntimeStatePill.from_dict(states_item_data)

            states.append(states_item)

        def _parse_icon(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        icon = _parse_icon(d.pop("icon", UNSET))

        loaded_count = d.pop("loaded_count", UNSET)

        open_operation_count = d.pop("open_operation_count", UNSET)

        pending_approval_count = d.pop("pending_approval_count", UNSET)

        runtime_object_type_read = cls(
            display_name=display_name,
            name=name,
            states=states,
            icon=icon,
            loaded_count=loaded_count,
            open_operation_count=open_operation_count,
            pending_approval_count=pending_approval_count,
        )

        runtime_object_type_read.additional_properties = d
        return runtime_object_type_read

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
