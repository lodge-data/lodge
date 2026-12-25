from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="DeleteRole")


@_attrs_define
class DeleteRole:
    """
    Attributes:
        op (Literal['delete_role']):  Default: 'delete_role'.
        role_id (UUID):
    """

    role_id: UUID
    op: Literal["delete_role"] = "delete_role"

    def to_dict(self) -> dict[str, Any]:
        op = self.op

        role_id = str(self.role_id)

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "op": op,
                "role_id": role_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        op = cast(Literal["delete_role"], d.pop("op"))
        if op != "delete_role":
            raise ValueError(f"op must match const 'delete_role', got '{op}'")

        role_id = UUID(d.pop("role_id"))

        delete_role = cls(
            op=op,
            role_id=role_id,
        )

        return delete_role
