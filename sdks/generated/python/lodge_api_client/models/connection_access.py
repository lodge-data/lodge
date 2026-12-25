from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.connection_access_audience import ConnectionAccessAudience
from ..types import UNSET, Unset

T = TypeVar("T", bound="ConnectionAccess")


@_attrs_define
class ConnectionAccess:
    """
    Attributes:
        allowed_actions (list[str] | Unset):
        audience (ConnectionAccessAudience | Unset):  Default: ConnectionAccessAudience.PERSONAL.
        background_enabled (bool | Unset):  Default: False.
        project_ids (list[UUID] | Unset):
    """

    allowed_actions: list[str] | Unset = UNSET
    audience: ConnectionAccessAudience | Unset = ConnectionAccessAudience.PERSONAL
    background_enabled: bool | Unset = False
    project_ids: list[UUID] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        allowed_actions: list[str] | Unset = UNSET
        if not isinstance(self.allowed_actions, Unset):
            allowed_actions = self.allowed_actions

        audience: str | Unset = UNSET
        if not isinstance(self.audience, Unset):
            audience = self.audience.value

        background_enabled = self.background_enabled

        project_ids: list[str] | Unset = UNSET
        if not isinstance(self.project_ids, Unset):
            project_ids = []
            for project_ids_item_data in self.project_ids:
                project_ids_item = str(project_ids_item_data)
                project_ids.append(project_ids_item)

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if allowed_actions is not UNSET:
            field_dict["allowed_actions"] = allowed_actions
        if audience is not UNSET:
            field_dict["audience"] = audience
        if background_enabled is not UNSET:
            field_dict["background_enabled"] = background_enabled
        if project_ids is not UNSET:
            field_dict["project_ids"] = project_ids

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        allowed_actions = cast(list[str], d.pop("allowed_actions", UNSET))

        _audience = d.pop("audience", UNSET)
        audience: ConnectionAccessAudience | Unset
        if isinstance(_audience, Unset):
            audience = UNSET
        else:
            audience = ConnectionAccessAudience(_audience)

        background_enabled = d.pop("background_enabled", UNSET)

        _project_ids = d.pop("project_ids", UNSET)
        project_ids: list[UUID] | Unset = UNSET
        if _project_ids is not UNSET:
            project_ids = []
            for project_ids_item_data in _project_ids:
                project_ids_item = UUID(project_ids_item_data)

                project_ids.append(project_ids_item)

        connection_access = cls(
            allowed_actions=allowed_actions,
            audience=audience,
            background_enabled=background_enabled,
            project_ids=project_ids,
        )

        connection_access.additional_properties = d
        return connection_access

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
