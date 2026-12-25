from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="RenameKey")


@_attrs_define
class RenameKey:
    """
    Attributes:
        dimension_id (UUID):
        key_id (UUID):
        name (str):
        op (Literal['rename_key']):  Default: 'rename_key'.
    """

    dimension_id: UUID
    key_id: UUID
    name: str
    op: Literal["rename_key"] = "rename_key"

    def to_dict(self) -> dict[str, Any]:
        dimension_id = str(self.dimension_id)

        key_id = str(self.key_id)

        name = self.name

        op = self.op

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "dimension_id": dimension_id,
                "key_id": key_id,
                "name": name,
                "op": op,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        dimension_id = UUID(d.pop("dimension_id"))

        key_id = UUID(d.pop("key_id"))

        name = d.pop("name")

        op = cast(Literal["rename_key"], d.pop("op"))
        if op != "rename_key":
            raise ValueError(f"op must match const 'rename_key', got '{op}'")

        rename_key = cls(
            dimension_id=dimension_id,
            key_id=key_id,
            name=name,
            op=op,
        )

        return rename_key
