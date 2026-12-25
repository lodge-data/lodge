from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="DeleteKey")


@_attrs_define
class DeleteKey:
    """
    Attributes:
        dimension_id (UUID):
        key_id (UUID):
        op (Literal['delete_key']):  Default: 'delete_key'.
    """

    dimension_id: UUID
    key_id: UUID
    op: Literal["delete_key"] = "delete_key"

    def to_dict(self) -> dict[str, Any]:
        dimension_id = str(self.dimension_id)

        key_id = str(self.key_id)

        op = self.op

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "dimension_id": dimension_id,
                "key_id": key_id,
                "op": op,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        dimension_id = UUID(d.pop("dimension_id"))

        key_id = UUID(d.pop("key_id"))

        op = cast(Literal["delete_key"], d.pop("op"))
        if op != "delete_key":
            raise ValueError(f"op must match const 'delete_key', got '{op}'")

        delete_key = cls(
            dimension_id=dimension_id,
            key_id=key_id,
            op=op,
        )

        return delete_key
