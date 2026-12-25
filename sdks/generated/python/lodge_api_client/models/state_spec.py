from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.state_def import StateDef
    from ..models.state_spec_map import StateSpecMap


T = TypeVar("T", bound="StateSpec")


@_attrs_define
class StateSpec:
    """Drives the entity's lifecycle state from one field.

    A value absent from ``map`` leaves the state unchanged: a machine that
    reports a cycle count does not move out of ``running``.

        Attributes:
            field (str):
            initial (str):
            map_ (StateSpecMap):
            states (list[StateDef]):
            context_fields (list[str] | Unset):
    """

    field: str
    initial: str
    map_: StateSpecMap
    states: list[StateDef]
    context_fields: list[str] | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        field = self.field

        initial = self.initial

        map_ = self.map_.to_dict()

        states = []
        for states_item_data in self.states:
            states_item = states_item_data.to_dict()
            states.append(states_item)

        context_fields: list[str] | Unset = UNSET
        if not isinstance(self.context_fields, Unset):
            context_fields = self.context_fields

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "field": field,
                "initial": initial,
                "map": map_,
                "states": states,
            }
        )
        if context_fields is not UNSET:
            field_dict["context_fields"] = context_fields

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.state_def import StateDef  # noqa: PLC0415
        from ..models.state_spec_map import StateSpecMap  # noqa: PLC0415

        d = dict(src_dict)
        field = d.pop("field")

        initial = d.pop("initial")

        map_ = StateSpecMap.from_dict(d.pop("map"))

        states = []
        _states = d.pop("states")
        for states_item_data in _states:
            states_item = StateDef.from_dict(states_item_data)

            states.append(states_item)

        context_fields = cast(list[str], d.pop("context_fields", UNSET))

        state_spec = cls(
            field=field,
            initial=initial,
            map_=map_,
            states=states,
            context_fields=context_fields,
        )

        return state_spec
