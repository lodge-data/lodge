from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

T = TypeVar("T", bound="DeleteDimension")


@_attrs_define
class DeleteDimension:
    """
    Attributes:
        dimension_id (UUID):
        op (Literal['delete_dimension']):  Default: 'delete_dimension'.
    """

    dimension_id: UUID
    op: Literal["delete_dimension"] = "delete_dimension"

    def to_dict(self) -> dict[str, Any]:
        dimension_id = str(self.dimension_id)

        op = self.op

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "dimension_id": dimension_id,
                "op": op,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        dimension_id = UUID(d.pop("dimension_id"))

        op = cast(Literal["delete_dimension"], d.pop("op"))
        if op != "delete_dimension":
            raise ValueError(f"op must match const 'delete_dimension', got '{op}'")

        delete_dimension = cls(
            dimension_id=dimension_id,
            op=op,
        )

        return delete_dimension
