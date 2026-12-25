from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="LandingAppRead")


@_attrs_define
class LandingAppRead:
    """
    Attributes:
        app_workspace_id (UUID):
        name (str):
        project_id (UUID):
        project_name (str):
    """

    app_workspace_id: UUID
    name: str
    project_id: UUID
    project_name: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        app_workspace_id = str(self.app_workspace_id)

        name = self.name

        project_id = str(self.project_id)

        project_name = self.project_name

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "app_workspace_id": app_workspace_id,
                "name": name,
                "project_id": project_id,
                "project_name": project_name,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        app_workspace_id = UUID(d.pop("app_workspace_id"))

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        project_name = d.pop("project_name")

        landing_app_read = cls(
            app_workspace_id=app_workspace_id,
            name=name,
            project_id=project_id,
            project_name=project_name,
        )

        landing_app_read.additional_properties = d
        return landing_app_read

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
