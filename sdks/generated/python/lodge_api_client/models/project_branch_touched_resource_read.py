from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="ProjectBranchTouchedResourceRead")


@_attrs_define
class ProjectBranchTouchedResourceRead:
    """
    Attributes:
        change_type (str):
        display_name (str):
        logical_resource_id (UUID):
        resource_id (UUID):
        resource_kind (str):
    """

    change_type: str
    display_name: str
    logical_resource_id: UUID
    resource_id: UUID
    resource_kind: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        change_type = self.change_type

        display_name = self.display_name

        logical_resource_id = str(self.logical_resource_id)

        resource_id = str(self.resource_id)

        resource_kind = self.resource_kind

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "change_type": change_type,
                "display_name": display_name,
                "logical_resource_id": logical_resource_id,
                "resource_id": resource_id,
                "resource_kind": resource_kind,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        change_type = d.pop("change_type")

        display_name = d.pop("display_name")

        logical_resource_id = UUID(d.pop("logical_resource_id"))

        resource_id = UUID(d.pop("resource_id"))

        resource_kind = d.pop("resource_kind")

        project_branch_touched_resource_read = cls(
            change_type=change_type,
            display_name=display_name,
            logical_resource_id=logical_resource_id,
            resource_id=resource_id,
            resource_kind=resource_kind,
        )

        project_branch_touched_resource_read.additional_properties = d
        return project_branch_touched_resource_read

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
