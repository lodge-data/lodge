from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="ApproveRuleInputs")


@_attrs_define
class ApproveRuleInputs:
    """Approve what an existing data-reading rule reads, so it starts giving access.

    A rule that follows linked records gives nobody keys until a person
    approves its inputs. Creating or changing such a rule in a change approves
    them already; this operation is for a rule saved earlier without approval.

        Attributes:
            op (Literal['approve_rule_inputs']):  Default: 'approve_rule_inputs'.
            rule_id (UUID):
    """

    rule_id: UUID
    op: Literal["approve_rule_inputs"] = "approve_rule_inputs"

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
        op = cast(Literal["approve_rule_inputs"], d.pop("op"))
        if op != "approve_rule_inputs":
            raise ValueError(f"op must match const 'approve_rule_inputs', got '{op}'")

        rule_id = UUID(d.pop("rule_id"))

        approve_rule_inputs = cls(
            op=op,
            rule_id=rule_id,
        )

        return approve_rule_inputs
