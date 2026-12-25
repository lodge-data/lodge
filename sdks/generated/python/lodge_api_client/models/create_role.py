from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define

from ..types import UNSET, Unset

T = TypeVar("T", bound="CreateRole")


@_attrs_define
class CreateRole:
    """A project role. Name its capabilities, or copy them from another role.

    Attributes:
        key (str):
        name (str):
        op (Literal['create_role']):  Default: 'create_role'.
        capabilities (list[str] | None | Unset):
        copy_from_role_id (None | Unset | UUID):
        description (None | str | Unset):
        id (None | Unset | UUID):
    """

    key: str
    name: str
    op: Literal["create_role"] = "create_role"
    capabilities: list[str] | None | Unset = UNSET
    copy_from_role_id: None | Unset | UUID = UNSET
    description: None | str | Unset = UNSET
    id: None | Unset | UUID = UNSET

    def to_dict(self) -> dict[str, Any]:
        key = self.key

        name = self.name

        op = self.op

        capabilities: list[str] | None | Unset
        if isinstance(self.capabilities, Unset):
            capabilities = UNSET
        elif isinstance(self.capabilities, list):
            capabilities = self.capabilities

        else:
            capabilities = self.capabilities

        copy_from_role_id: None | str | Unset
        if isinstance(self.copy_from_role_id, Unset):
            copy_from_role_id = UNSET
        elif isinstance(self.copy_from_role_id, UUID):
            copy_from_role_id = str(self.copy_from_role_id)
        else:
            copy_from_role_id = self.copy_from_role_id

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        id: None | str | Unset
        if isinstance(self.id, Unset):
            id = UNSET
        elif isinstance(self.id, UUID):
            id = str(self.id)
        else:
            id = self.id

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "key": key,
                "name": name,
                "op": op,
            }
        )
        if capabilities is not UNSET:
            field_dict["capabilities"] = capabilities
        if copy_from_role_id is not UNSET:
            field_dict["copy_from_role_id"] = copy_from_role_id
        if description is not UNSET:
            field_dict["description"] = description
        if id is not UNSET:
            field_dict["id"] = id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        key = d.pop("key")

        name = d.pop("name")

        op = cast(Literal["create_role"], d.pop("op"))
        if op != "create_role":
            raise ValueError(f"op must match const 'create_role', got '{op}'")

        def _parse_capabilities(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                capabilities_type_0 = cast(list[str], data)

                return capabilities_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        capabilities = _parse_capabilities(d.pop("capabilities", UNSET))

        def _parse_copy_from_role_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                copy_from_role_id_type_0 = UUID(data)

                return copy_from_role_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        copy_from_role_id = _parse_copy_from_role_id(d.pop("copy_from_role_id", UNSET))

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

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

        create_role = cls(
            key=key,
            name=name,
            op=op,
            capabilities=capabilities,
            copy_from_role_id=copy_from_role_id,
            description=description,
            id=id,
        )

        return create_role
