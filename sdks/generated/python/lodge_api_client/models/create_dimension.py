from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..models.create_dimension_kind import CreateDimensionKind
from ..types import UNSET, Unset

T = TypeVar("T", bound="CreateDimension")


@_attrs_define
class CreateDimension:
    """
    Attributes:
        key (str):
        name (str):
        op (Literal['create_dimension']):  Default: 'create_dimension'.
        id (None | Unset | UUID):
        kind (CreateDimensionKind | Unset):  Default: CreateDimensionKind.SCOPE.
    """

    key: str
    name: str
    op: Literal["create_dimension"] = "create_dimension"
    id: None | Unset | UUID = UNSET
    kind: CreateDimensionKind | Unset = CreateDimensionKind.SCOPE

    def to_dict(self) -> dict[str, Any]:
        key = self.key

        name = self.name

        op = self.op

        id: None | str | Unset
        if isinstance(self.id, Unset):
            id = UNSET
        elif isinstance(self.id, UUID):
            id = str(self.id)
        else:
            id = self.id

        kind: str | Unset = UNSET
        if not isinstance(self.kind, Unset):
            kind = self.kind.value

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "key": key,
                "name": name,
                "op": op,
            }
        )
        if id is not UNSET:
            field_dict["id"] = id
        if kind is not UNSET:
            field_dict["kind"] = kind

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        key = d.pop("key")

        name = d.pop("name")

        op = cast(Literal["create_dimension"], d.pop("op"))
        if op != "create_dimension":
            raise ValueError(f"op must match const 'create_dimension', got '{op}'")

        def _parse_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                id_type_0 = UUID(data)

                return id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        id = _parse_id(d.pop("id", UNSET))

        _kind = d.pop("kind", UNSET)
        kind: CreateDimensionKind | Unset
        if isinstance(_kind, Unset):
            kind = UNSET
        else:
            kind = CreateDimensionKind(_kind)

        create_dimension = cls(
            key=key,
            name=name,
            op=op,
            id=id,
            kind=kind,
        )

        return create_dimension
