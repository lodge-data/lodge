from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="AppTestVersion")


@_attrs_define
class AppTestVersion:
    """An app as it stands on one of the caller's own open branches.

    Attributes:
        app_id (UUID):
        branch_id (UUID):
        branch_name (str):
        name (str):
        updated_at (datetime.datetime):
    """

    app_id: UUID
    branch_id: UUID
    branch_name: str
    name: str
    updated_at: datetime.datetime
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        app_id = str(self.app_id)

        branch_id = str(self.branch_id)

        branch_name = self.branch_name

        name = self.name

        updated_at = self.updated_at.isoformat()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "app_id": app_id,
                "branch_id": branch_id,
                "branch_name": branch_name,
                "name": name,
                "updated_at": updated_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        app_id = UUID(d.pop("app_id"))

        branch_id = UUID(d.pop("branch_id"))

        branch_name = d.pop("branch_name")

        name = d.pop("name")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        app_test_version = cls(
            app_id=app_id,
            branch_id=branch_id,
            branch_name=branch_name,
            name=name,
            updated_at=updated_at,
        )

        app_test_version.additional_properties = d
        return app_test_version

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
