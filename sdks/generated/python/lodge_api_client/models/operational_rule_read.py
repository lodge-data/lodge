from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.operational_rule_read_condition import OperationalRuleReadCondition
    from ..models.operational_rule_read_parameter_bindings import OperationalRuleReadParameterBindings
    from ..models.operational_rule_read_trigger_config import OperationalRuleReadTriggerConfig


T = TypeVar("T", bound="OperationalRuleRead")


@_attrs_define
class OperationalRuleRead:
    """
    Attributes:
        condition (OperationalRuleReadCondition):
        effect_kind (str):
        enabled (bool):
        entity_type (str):
        id (UUID):
        name (str):
        operation_type_id (UUID):
        parameter_bindings (OperationalRuleReadParameterBindings):
        severity (str):
        timezone_name (str):
        trigger_config (OperationalRuleReadTriggerConfig):
        trigger_kind (str):
        description (None | str | Unset):
        last_fired_bucket (datetime.datetime | None | Unset):
        next_fire_at (datetime.datetime | None | Unset):
        project_branch_id (None | Unset | UUID):
    """

    condition: OperationalRuleReadCondition
    effect_kind: str
    enabled: bool
    entity_type: str
    id: UUID
    name: str
    operation_type_id: UUID
    parameter_bindings: OperationalRuleReadParameterBindings
    severity: str
    timezone_name: str
    trigger_config: OperationalRuleReadTriggerConfig
    trigger_kind: str
    description: None | str | Unset = UNSET
    last_fired_bucket: datetime.datetime | None | Unset = UNSET
    next_fire_at: datetime.datetime | None | Unset = UNSET
    project_branch_id: None | Unset | UUID = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        condition = self.condition.to_dict()

        effect_kind = self.effect_kind

        enabled = self.enabled

        entity_type = self.entity_type

        id = str(self.id)

        name = self.name

        operation_type_id = str(self.operation_type_id)

        parameter_bindings = self.parameter_bindings.to_dict()

        severity = self.severity

        timezone_name = self.timezone_name

        trigger_config = self.trigger_config.to_dict()

        trigger_kind = self.trigger_kind

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        last_fired_bucket: None | str | Unset
        if isinstance(self.last_fired_bucket, Unset):
            last_fired_bucket = UNSET
        elif isinstance(self.last_fired_bucket, datetime.datetime):
            last_fired_bucket = self.last_fired_bucket.isoformat()
        else:
            last_fired_bucket = self.last_fired_bucket

        next_fire_at: None | str | Unset
        if isinstance(self.next_fire_at, Unset):
            next_fire_at = UNSET
        elif isinstance(self.next_fire_at, datetime.datetime):
            next_fire_at = self.next_fire_at.isoformat()
        else:
            next_fire_at = self.next_fire_at

        project_branch_id: None | str | Unset
        if isinstance(self.project_branch_id, Unset):
            project_branch_id = UNSET
        elif isinstance(self.project_branch_id, UUID):
            project_branch_id = str(self.project_branch_id)
        else:
            project_branch_id = self.project_branch_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "condition": condition,
                "effect_kind": effect_kind,
                "enabled": enabled,
                "entity_type": entity_type,
                "id": id,
                "name": name,
                "operation_type_id": operation_type_id,
                "parameter_bindings": parameter_bindings,
                "severity": severity,
                "timezone_name": timezone_name,
                "trigger_config": trigger_config,
                "trigger_kind": trigger_kind,
            }
        )
        if description is not UNSET:
            field_dict["description"] = description
        if last_fired_bucket is not UNSET:
            field_dict["last_fired_bucket"] = last_fired_bucket
        if next_fire_at is not UNSET:
            field_dict["next_fire_at"] = next_fire_at
        if project_branch_id is not UNSET:
            field_dict["project_branch_id"] = project_branch_id

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.operational_rule_read_condition import OperationalRuleReadCondition  # noqa: PLC0415
        from ..models.operational_rule_read_parameter_bindings import OperationalRuleReadParameterBindings  # noqa: PLC0415
        from ..models.operational_rule_read_trigger_config import OperationalRuleReadTriggerConfig  # noqa: PLC0415

        d = dict(src_dict)
        condition = OperationalRuleReadCondition.from_dict(d.pop("condition"))

        effect_kind = d.pop("effect_kind")

        enabled = d.pop("enabled")

        entity_type = d.pop("entity_type")

        id = UUID(d.pop("id"))

        name = d.pop("name")

        operation_type_id = UUID(d.pop("operation_type_id"))

        parameter_bindings = OperationalRuleReadParameterBindings.from_dict(d.pop("parameter_bindings"))

        severity = d.pop("severity")

        timezone_name = d.pop("timezone_name")

        trigger_config = OperationalRuleReadTriggerConfig.from_dict(d.pop("trigger_config"))

        trigger_kind = d.pop("trigger_kind")

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_last_fired_bucket(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_fired_bucket_type_0 = datetime.datetime.fromisoformat(data)

                return last_fired_bucket_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        last_fired_bucket = _parse_last_fired_bucket(d.pop("last_fired_bucket", UNSET))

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

        def _parse_project_branch_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                project_branch_id_type_0 = UUID(data)

                return project_branch_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        project_branch_id = _parse_project_branch_id(d.pop("project_branch_id", UNSET))

        operational_rule_read = cls(
            condition=condition,
            effect_kind=effect_kind,
            enabled=enabled,
            entity_type=entity_type,
            id=id,
            name=name,
            operation_type_id=operation_type_id,
            parameter_bindings=parameter_bindings,
            severity=severity,
            timezone_name=timezone_name,
            trigger_config=trigger_config,
            trigger_kind=trigger_kind,
            description=description,
            last_fired_bucket=last_fired_bucket,
            next_fire_at=next_fire_at,
            project_branch_id=project_branch_id,
        )

        operational_rule_read.additional_properties = d
        return operational_rule_read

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
