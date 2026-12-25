from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="SetMemberRole")


@_attrs_define
class SetMemberRole:
    """Make a person a project member with this role, or change their role.

    Attributes:
        op (Literal['set_member_role']):  Default: 'set_member_role'.
        role_id (UUID):
        user_id (UUID):
    """

    role_id: UUID
    user_id: UUID
    op: Literal["set_member_role"] = "set_member_role"

    def to_dict(self) -> dict[str, Any]:
        op = self.op

        role_id = str(self.role_id)

        user_id = str(self.user_id)

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "op": op,
                "role_id": role_id,
                "user_id": user_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        op = cast(Literal["set_member_role"], d.pop("op"))
        if op != "set_member_role":
            raise ValueError(f"op must match const 'set_member_role', got '{op}'")

        role_id = UUID(d.pop("role_id"))

        user_id = UUID(d.pop("user_id"))

        set_member_role = cls(
            op=op,
            role_id=role_id,
            user_id=user_id,
        )

        return set_member_role
