from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.operational_rule_create_condition import OperationalRuleCreateCondition
    from ..models.operational_rule_create_parameter_bindings import OperationalRuleCreateParameterBindings
    from ..models.operational_rule_create_trigger_config import OperationalRuleCreateTriggerConfig


T = TypeVar("T", bound="OperationalRuleCreate")


@_attrs_define
class OperationalRuleCreate:
    """
    Attributes:
        entity_type (str):
        name (str):
        operation_type_id (UUID):
        project_id (UUID):
        trigger_kind (str):
        condition (OperationalRuleCreateCondition | Unset): Filter as {'property': 'response_due', 'op': 'lt', 'value':
            {'relative': 'today'}}. Ordered comparisons support numbers, ISO dates, timezone-aware ISO datetimes,
            {'relative': 'today'} in the rule timezone, and {'relative': 'now'} as a UTC instant. Date and datetime types
            cannot be mixed.
        description (None | str | Unset):
        effect_kind (str | Unset):  Default: 'propose_operation'.
        parameter_bindings (OperationalRuleCreateParameterBindings | Unset): Each operation parameter is a scalar
            literal or exactly one of {'literal': value}, {'property': 'name'}, {'event': 'name'}, {'record': 'id' or
            'name'} for the object itself, or {'linked': {'relationship': 'name', 'property': 'name'}} for the object linked
            last by that relationship; 'direction': 'in' follows it backwards, and 'record' in place of 'property' takes the
            linked object's ID or name.
        severity (str | Unset):  Default: 'warning'.
        trigger_config (OperationalRuleCreateTriggerConfig | Unset): Trigger-specific fields: schedule uses schedule
            (cron) and optional state; state_dwell uses state and threshold_seconds; property_changed uses property; all
            triggers accept timezone as an IANA timezone, default UTC.
    """

    entity_type: str
    name: str
    operation_type_id: UUID
    project_id: UUID
    trigger_kind: str
    condition: OperationalRuleCreateCondition | Unset = UNSET
    description: None | str | Unset = UNSET
    effect_kind: str | Unset = "propose_operation"
    parameter_bindings: OperationalRuleCreateParameterBindings | Unset = UNSET
    severity: str | Unset = "warning"
    trigger_config: OperationalRuleCreateTriggerConfig | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_type = self.entity_type

        name = self.name

        operation_type_id = str(self.operation_type_id)

        project_id = str(self.project_id)

        trigger_kind = self.trigger_kind

        condition: dict[str, Any] | Unset = UNSET
        if not isinstance(self.condition, Unset):
            condition = self.condition.to_dict()

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        effect_kind = self.effect_kind

        parameter_bindings: dict[str, Any] | Unset = UNSET
        if not isinstance(self.parameter_bindings, Unset):
            parameter_bindings = self.parameter_bindings.to_dict()

        severity = self.severity

        trigger_config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.trigger_config, Unset):
            trigger_config = self.trigger_config.to_dict()

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_type": entity_type,
                "name": name,
                "operation_type_id": operation_type_id,
                "project_id": project_id,
                "trigger_kind": trigger_kind,
            }
        )
        if condition is not UNSET:
            field_dict["condition"] = condition
        if description is not UNSET:
            field_dict["description"] = description
        if effect_kind is not UNSET:
            field_dict["effect_kind"] = effect_kind
        if parameter_bindings is not UNSET:
            field_dict["parameter_bindings"] = parameter_bindings
        if severity is not UNSET:
            field_dict["severity"] = severity
        if trigger_config is not UNSET:
            field_dict["trigger_config"] = trigger_config

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.operational_rule_create_condition import OperationalRuleCreateCondition  # noqa: PLC0415
        from ..models.operational_rule_create_parameter_bindings import OperationalRuleCreateParameterBindings  # noqa: PLC0415
        from ..models.operational_rule_create_trigger_config import OperationalRuleCreateTriggerConfig  # noqa: PLC0415

        d = dict(src_dict)
        entity_type = d.pop("entity_type")

        name = d.pop("name")

        operation_type_id = UUID(d.pop("operation_type_id"))

        project_id = UUID(d.pop("project_id"))

        trigger_kind = d.pop("trigger_kind")

        _condition = d.pop("condition", UNSET)
        condition: OperationalRuleCreateCondition | Unset
        if isinstance(_condition, Unset):
            condition = UNSET
        else:
            condition = OperationalRuleCreateCondition.from_dict(_condition)

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        effect_kind = d.pop("effect_kind", UNSET)

        _parameter_bindings = d.pop("parameter_bindings", UNSET)
        parameter_bindings: OperationalRuleCreateParameterBindings | Unset
        if isinstance(_parameter_bindings, Unset):
            parameter_bindings = UNSET
        else:
            parameter_bindings = OperationalRuleCreateParameterBindings.from_dict(_parameter_bindings)

        severity = d.pop("severity", UNSET)

        _trigger_config = d.pop("trigger_config", UNSET)
        trigger_config: OperationalRuleCreateTriggerConfig | Unset
        if isinstance(_trigger_config, Unset):
            trigger_config = UNSET
        else:
            trigger_config = OperationalRuleCreateTriggerConfig.from_dict(_trigger_config)

        operational_rule_create = cls(
            entity_type=entity_type,
            name=name,
            operation_type_id=operation_type_id,
            project_id=project_id,
            trigger_kind=trigger_kind,
            condition=condition,
            description=description,
            effect_kind=effect_kind,
            parameter_bindings=parameter_bindings,
            severity=severity,
            trigger_config=trigger_config,
        )

        operational_rule_create.additional_properties = d
        return operational_rule_create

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
