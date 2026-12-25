from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define

from ..models.dependency_rule_direction import DependencyRuleDirection
from ..types import UNSET, Unset

T = TypeVar("T", bound="DependencyRule")


@_attrs_define
class DependencyRule:
    """
    Attributes:
        direction (DependencyRuleDirection):
        next_state (str):
        relationship_type (str):
        state (str):
        entity_types (list[str] | Unset):
    """

    direction: DependencyRuleDirection
    next_state: str
    relationship_type: str
    state: str
    entity_types: list[str] | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        direction = self.direction.value

        next_state = self.next_state

        relationship_type = self.relationship_type

        state = self.state

        entity_types: list[str] | Unset = UNSET
        if not isinstance(self.entity_types, Unset):
            entity_types = self.entity_types

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "direction": direction,
                "next_state": next_state,
                "relationship_type": relationship_type,
                "state": state,
            }
        )
        if entity_types is not UNSET:
            field_dict["entity_types"] = entity_types

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        direction = DependencyRuleDirection(d.pop("direction"))

        next_state = d.pop("next_state")

        relationship_type = d.pop("relationship_type")

        state = d.pop("state")

        entity_types = cast(list[str], d.pop("entity_types", UNSET))

        dependency_rule = cls(
            direction=direction,
            next_state=next_state,
            relationship_type=relationship_type,
            state=state,
            entity_types=entity_types,
        )

        return dependency_rule
