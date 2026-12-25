from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="RenameDimension")


@_attrs_define
class RenameDimension:
    """
    Attributes:
        dimension_id (UUID):
        name (str):
        op (Literal['rename_dimension']):  Default: 'rename_dimension'.
    """

    dimension_id: UUID
    name: str
    op: Literal["rename_dimension"] = "rename_dimension"

    def to_dict(self) -> dict[str, Any]:
        dimension_id = str(self.dimension_id)

        name = self.name

        op = self.op

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "dimension_id": dimension_id,
                "name": name,
                "op": op,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        dimension_id = UUID(d.pop("dimension_id"))

        name = d.pop("name")

        op = cast(Literal["rename_dimension"], d.pop("op"))
        if op != "rename_dimension":
            raise ValueError(f"op must match const 'rename_dimension', got '{op}'")

        rename_dimension = cls(
            dimension_id=dimension_id,
            name=name,
            op=op,
        )

        return rename_dimension
