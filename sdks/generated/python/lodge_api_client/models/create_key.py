from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

T = TypeVar("T", bound="CreateKey")


@_attrs_define
class CreateKey:
    """
    Attributes:
        dimension_id (UUID):
        op (Literal['create_key']):  Default: 'create_key'.
        value (str):
        id (None | Unset | UUID):
        name (None | str | Unset):
        sealed (bool | Unset):  Default: False.
    """

    dimension_id: UUID
    value: str
    op: Literal["create_key"] = "create_key"
    id: None | Unset | UUID = UNSET
    name: None | str | Unset = UNSET
    sealed: bool | Unset = False

    def to_dict(self) -> dict[str, Any]:
        dimension_id = str(self.dimension_id)

        op = self.op

        value = self.value

        id: None | str | Unset
        if isinstance(self.id, Unset):
            id = UNSET
        elif isinstance(self.id, UUID):
            id = str(self.id)
        else:
            id = self.id

        name: None | str | Unset
        if isinstance(self.name, Unset):
            name = UNSET
        else:
            name = self.name

        sealed = self.sealed

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "dimension_id": dimension_id,
                "op": op,
                "value": value,
            }
        )
        if id is not UNSET:
            field_dict["id"] = id
        if name is not UNSET:
            field_dict["name"] = name
        if sealed is not UNSET:
            field_dict["sealed"] = sealed

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        dimension_id = UUID(d.pop("dimension_id"))

        op = cast(Literal["create_key"], d.pop("op"))
        if op != "create_key":
            raise ValueError(f"op must match const 'create_key', got '{op}'")

        value = d.pop("value")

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

        def _parse_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        name = _parse_name(d.pop("name", UNSET))

        sealed = d.pop("sealed", UNSET)

        create_key = cls(
            dimension_id=dimension_id,
            op=op,
            value=value,
            id=id,
            name=name,
            sealed=sealed,
        )

        return create_key
