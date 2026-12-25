from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="RemoveMember")


@_attrs_define
class RemoveMember:
    """
    Attributes:
        op (Literal['remove_member']):  Default: 'remove_member'.
        user_id (UUID):
    """

    user_id: UUID
    op: Literal["remove_member"] = "remove_member"

    def to_dict(self) -> dict[str, Any]:
        op = self.op

        user_id = str(self.user_id)

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "op": op,
                "user_id": user_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        op = cast(Literal["remove_member"], d.pop("op"))
        if op != "remove_member":
            raise ValueError(f"op must match const 'remove_member', got '{op}'")

        user_id = UUID(d.pop("user_id"))

        remove_member = cls(
            op=op,
            user_id=user_id,
        )

        return remove_member
