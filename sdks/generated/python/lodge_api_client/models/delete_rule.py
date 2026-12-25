from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="DeleteRule")


@_attrs_define
class DeleteRule:
    """
    Attributes:
        op (Literal['delete_rule']):  Default: 'delete_rule'.
        rule_id (UUID):
    """

    rule_id: UUID
    op: Literal["delete_rule"] = "delete_rule"

    def to_dict(self) -> dict[str, Any]:
        op = self.op

        rule_id = str(self.rule_id)

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "op": op,
                "rule_id": rule_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        op = cast(Literal["delete_rule"], d.pop("op"))
        if op != "delete_rule":
            raise ValueError(f"op must match const 'delete_rule', got '{op}'")

        rule_id = UUID(d.pop("rule_id"))

        delete_rule = cls(
            op=op,
            rule_id=rule_id,
        )

        return delete_rule
