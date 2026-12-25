from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AccessSetupMember")


@_attrs_define
class AccessSetupMember:
    """
    Attributes:
        email (str):
        name (str):
        owner (bool):
        role_id (None | UUID):
        role_key (None | str):
        role_name (None | str):
        user_id (UUID):
    """

    email: str
    name: str
    owner: bool
    role_id: None | UUID
    role_key: None | str
    role_name: None | str
    user_id: UUID
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        email = self.email

        name = self.name

        owner = self.owner

        role_id: None | str
        if isinstance(self.role_id, UUID):
            role_id = str(self.role_id)
        else:
            role_id = self.role_id

        role_key: None | str
        role_key = self.role_key

        role_name: None | str
        role_name = self.role_name

        user_id = str(self.user_id)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "email": email,
                "name": name,
                "owner": owner,
                "role_id": role_id,
                "role_key": role_key,
                "role_name": role_name,
                "user_id": user_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        email = d.pop("email")

        name = d.pop("name")

        owner = d.pop("owner")

        def _parse_role_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                role_id_type_0 = UUID(data)

                return role_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        role_id = _parse_role_id(d.pop("role_id"))

        def _parse_role_key(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        role_key = _parse_role_key(d.pop("role_key"))

        def _parse_role_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        role_name = _parse_role_name(d.pop("role_name"))

        user_id = UUID(d.pop("user_id"))

        access_setup_member = cls(
            email=email,
            name=name,
            owner=owner,
            role_id=role_id,
            role_key=role_key,
            role_name=role_name,
            user_id=user_id,
        )

        access_setup_member.additional_properties = d
        return access_setup_member

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
