from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.managed_pipeline_trigger_read_config import ManagedPipelineTriggerReadConfig


T = TypeVar("T", bound="ManagedPipelineTriggerRead")


@_attrs_define
class ManagedPipelineTriggerRead:
    """
    Attributes:
        config (ManagedPipelineTriggerReadConfig):
        created_at (datetime.datetime):
        definition_id (UUID):
        display_name (str):
        enabled (bool):
        id (UUID):
        last_fire_at (datetime.datetime | None):
        next_fire_at (datetime.datetime | None):
        project_id (UUID):
        trigger_key (str):
        trigger_type (str):
        updated_at (datetime.datetime):
    """

    config: ManagedPipelineTriggerReadConfig
    created_at: datetime.datetime
    definition_id: UUID
    display_name: str
    enabled: bool
    id: UUID
    last_fire_at: datetime.datetime | None
    next_fire_at: datetime.datetime | None
    project_id: UUID
    trigger_key: str
    trigger_type: str
    updated_at: datetime.datetime
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        config = self.config.to_dict()

        created_at = self.created_at.isoformat()

        definition_id = str(self.definition_id)

        display_name = self.display_name

        enabled = self.enabled

        id = str(self.id)

        last_fire_at: None | str
        if isinstance(self.last_fire_at, datetime.datetime):
            last_fire_at = self.last_fire_at.isoformat()
        else:
            last_fire_at = self.last_fire_at

        next_fire_at: None | str
        if isinstance(self.next_fire_at, datetime.datetime):
            next_fire_at = self.next_fire_at.isoformat()
        else:
            next_fire_at = self.next_fire_at

        project_id = str(self.project_id)

        trigger_key = self.trigger_key

        trigger_type = self.trigger_type

        updated_at = self.updated_at.isoformat()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "config": config,
                "created_at": created_at,
                "definition_id": definition_id,
                "display_name": display_name,
                "enabled": enabled,
                "id": id,
                "last_fire_at": last_fire_at,
                "next_fire_at": next_fire_at,
                "project_id": project_id,
                "trigger_key": trigger_key,
                "trigger_type": trigger_type,
                "updated_at": updated_at,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_trigger_read_config import ManagedPipelineTriggerReadConfig  # noqa: PLC0415

        d = dict(src_dict)
        config = ManagedPipelineTriggerReadConfig.from_dict(d.pop("config"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        definition_id = UUID(d.pop("definition_id"))

        display_name = d.pop("display_name")

        enabled = d.pop("enabled")

        id = UUID(d.pop("id"))

        def _parse_last_fire_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_fire_at_type_0 = datetime.datetime.fromisoformat(data)

                return last_fire_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_fire_at = _parse_last_fire_at(d.pop("last_fire_at"))

        def _parse_next_fire_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                next_fire_at_type_0 = datetime.datetime.fromisoformat(data)

                return next_fire_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        next_fire_at = _parse_next_fire_at(d.pop("next_fire_at"))

        project_id = UUID(d.pop("project_id"))

        trigger_key = d.pop("trigger_key")

        trigger_type = d.pop("trigger_type")

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        managed_pipeline_trigger_read = cls(
            config=config,
            created_at=created_at,
            definition_id=definition_id,
            display_name=display_name,
            enabled=enabled,
            id=id,
            last_fire_at=last_fire_at,
            next_fire_at=next_fire_at,
            project_id=project_id,
            trigger_key=trigger_key,
            trigger_type=trigger_type,
            updated_at=updated_at,
        )

        managed_pipeline_trigger_read.additional_properties = d
        return managed_pipeline_trigger_read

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
