from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AccessSetupRole")


@_attrs_define
class AccessSetupRole:
    """
    Attributes:
        builtin (bool):
        capabilities (list[str]):
        description (None | str):
        id (UUID):
        key (str):
        name (str):
        project_role (bool): Whether the role belongs to this project only.
    """

    builtin: bool
    capabilities: list[str]
    description: None | str
    id: UUID
    key: str
    name: str
    project_role: bool
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        builtin = self.builtin

        capabilities = self.capabilities

        description: None | str
        description = self.description

        id = str(self.id)

        key = self.key

        name = self.name

        project_role = self.project_role

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "builtin": builtin,
                "capabilities": capabilities,
                "description": description,
                "id": id,
                "key": key,
                "name": name,
                "project_role": project_role,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        builtin = d.pop("builtin")

        capabilities = cast(list[str], d.pop("capabilities"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        id = UUID(d.pop("id"))

        key = d.pop("key")

        name = d.pop("name")

        project_role = d.pop("project_role")

        access_setup_role = cls(
            builtin=builtin,
            capabilities=capabilities,
            description=description,
            id=id,
            key=key,
            name=name,
            project_role=project_role,
        )

        access_setup_role.additional_properties = d
        return access_setup_role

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
