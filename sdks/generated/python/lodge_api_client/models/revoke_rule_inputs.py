from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="RevokeRuleInputs")


@_attrs_define
class RevokeRuleInputs:
    """Withdraw input approvals, so the rule stops giving access from that content.

    Attributes:
        approval_ids (list[UUID]):
        op (Literal['revoke_rule_inputs']):  Default: 'revoke_rule_inputs'.
        rule_id (UUID):
    """

    approval_ids: list[UUID]
    rule_id: UUID
    op: Literal["revoke_rule_inputs"] = "revoke_rule_inputs"

    def to_dict(self) -> dict[str, Any]:
        approval_ids = []
        for approval_ids_item_data in self.approval_ids:
            approval_ids_item = str(approval_ids_item_data)
            approval_ids.append(approval_ids_item)

        op = self.op

        rule_id = str(self.rule_id)

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "approval_ids": approval_ids,
                "op": op,
                "rule_id": rule_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        approval_ids = []
        _approval_ids = d.pop("approval_ids")
        for approval_ids_item_data in _approval_ids:
            approval_ids_item = UUID(approval_ids_item_data)

            approval_ids.append(approval_ids_item)

        op = cast(Literal["revoke_rule_inputs"], d.pop("op"))
        if op != "revoke_rule_inputs":
            raise ValueError(f"op must match const 'revoke_rule_inputs', got '{op}'")

        rule_id = UUID(d.pop("rule_id"))

        revoke_rule_inputs = cls(
            approval_ids=approval_ids,
            op=op,
            rule_id=rule_id,
        )

        return revoke_rule_inputs
