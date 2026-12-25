from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.managed_pipeline_trigger_spec_config import ManagedPipelineTriggerSpecConfig


T = TypeVar("T", bound="ManagedPipelineTriggerSpec")


@_attrs_define
class ManagedPipelineTriggerSpec:
    """
    Attributes:
        trigger_key (str):
        trigger_type (str):
        config (ManagedPipelineTriggerSpecConfig | Unset):
        display_name (None | str | Unset):
        enabled (bool | Unset):  Default: True.
        next_fire_at (datetime.datetime | None | Unset):
    """

    trigger_key: str
    trigger_type: str
    config: ManagedPipelineTriggerSpecConfig | Unset = UNSET
    display_name: None | str | Unset = UNSET
    enabled: bool | Unset = True
    next_fire_at: datetime.datetime | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        trigger_key = self.trigger_key

        trigger_type = self.trigger_type

        config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.config, Unset):
            config = self.config.to_dict()

        display_name: None | str | Unset
        if isinstance(self.display_name, Unset):
            display_name = UNSET
        else:
            display_name = self.display_name

        enabled = self.enabled

        next_fire_at: None | str | Unset
        if isinstance(self.next_fire_at, Unset):
            next_fire_at = UNSET
        elif isinstance(self.next_fire_at, datetime.datetime):
            next_fire_at = self.next_fire_at.isoformat()
        else:
            next_fire_at = self.next_fire_at

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "trigger_key": trigger_key,
                "trigger_type": trigger_type,
            }
        )
        if config is not UNSET:
            field_dict["config"] = config
        if display_name is not UNSET:
            field_dict["display_name"] = display_name
        if enabled is not UNSET:
            field_dict["enabled"] = enabled
        if next_fire_at is not UNSET:
            field_dict["next_fire_at"] = next_fire_at

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.managed_pipeline_trigger_spec_config import ManagedPipelineTriggerSpecConfig  # noqa: PLC0415

        d = dict(src_dict)
        trigger_key = d.pop("trigger_key")

        trigger_type = d.pop("trigger_type")

        _config = d.pop("config", UNSET)
        config: ManagedPipelineTriggerSpecConfig | Unset
        if isinstance(_config, Unset):
            config = UNSET
        else:
            config = ManagedPipelineTriggerSpecConfig.from_dict(_config)

        def _parse_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        display_name = _parse_display_name(d.pop("display_name", UNSET))

        enabled = d.pop("enabled", UNSET)

        def _parse_next_fire_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                next_fire_at_type_0 = datetime.datetime.fromisoformat(data)

                return next_fire_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        next_fire_at = _parse_next_fire_at(d.pop("next_fire_at", UNSET))

        managed_pipeline_trigger_spec = cls(
            trigger_key=trigger_key,
            trigger_type=trigger_type,
            config=config,
            display_name=display_name,
            enabled=enabled,
            next_fire_at=next_fire_at,
        )

        managed_pipeline_trigger_spec.additional_properties = d
        return managed_pipeline_trigger_spec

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
