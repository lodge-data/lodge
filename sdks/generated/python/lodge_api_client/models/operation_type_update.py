from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.operation_approval_policy import OperationApprovalPolicy
    from ..models.operation_type_update_adapter_config_type_0 import OperationTypeUpdateAdapterConfigType0
    from ..models.operation_type_update_effect_schema_type_0 import OperationTypeUpdateEffectSchemaType0
    from ..models.operation_type_update_parameter_schema_type_0 import OperationTypeUpdateParameterSchemaType0


T = TypeVar("T", bound="OperationTypeUpdate")


@_attrs_define
class OperationTypeUpdate:
    """
    Attributes:
        adapter_config (None | OperationTypeUpdateAdapterConfigType0 | Unset):
        allowed_source_states (list[str] | None | Unset):
        approval_policy (None | OperationApprovalPolicy | Unset):
        description (None | str | Unset):
        display_name (None | str | Unset):
        effect_schema (None | OperationTypeUpdateEffectSchemaType0 | Unset): Graph writes: {} for none, or {'version':
            1, 'effects': [{'kind': 'update_target_properties', 'properties': {'priority': 'high', 'note': {'parameter':
            'note'}, 'closed_by': {'run': 'executed_by'}, 'closed_at': {'run': 'executed_at'}, 'closed_by_name': {'run':
            'executed_by_name'}}}, {'kind': 'create_relationship', 'relationship_type': 'case_part', 'from_ref': 'target',
            'to_ref': 'param:part_entity_id'}]}. Run bindings: id, proposed_by, approved_by, executed_by (user ids),
            proposed_at, approved_at, executed_at (ISO times), and proposed_by_name, approved_by_name, executed_by_name (the
            person's display name); each is null when the run has no such fact. create_entity can set state to a declared
            operational state, and upsert_related_entities takes state (one state for every item) or state_item_field (each
            item's own). Entity refs: target, entity:<id>, param:<parameter>, created:<ref>, linked:<relationship>,
            target_property_entity:<property>. update_entity, update_entity_state and the relationship effects also accept
            linked_all:<relationship> or param_all:<array parameter> (up to 1000 records, one side of a link) with optional
            exclude_refs, e.g. {'kind': 'create_relationship', 'relationship_type': 'escalation_holds', 'from_ref':
            'target', 'to_ref': 'param_all:job_ids'}. upsert_related_entities property bindings use {'item_field': 'name'}
            for each array item, and may also bind {'run': <field>} or {'now': true}; use direction 'related_to_target' or
            'target_to_related'. Add item_links to link each item to other existing records it names, e.g.
            {'relationship_type': 'reserves_part', 'entity_type': 'part', 'item_field': 'part_number', 'match': 'property',
            'match_property': 'part_number'} or match 'id' for an entity id. Property values bind {'parameter': '<name>'};
            {'target_property': '<name>'}, the target's live value when the action applies (keep it as the previous value so
            a restore action can write it back); {'run': '<field>'}; {'now': true}, the apply instant; {'target_entity_id':
            true}; or {'operation_run_id': true}, the same as {'run': 'id'}. '$parameter' and template strings are invalid.
            Use real declared property, parameter, and relationship names. Unknown keys and unsupported effect kinds are
            rejected.
        execution_adapter (None | str | Unset):
        parameter_schema (None | OperationTypeUpdateParameterSchemaType0 | Unset):
        resulting_state (None | str | Unset):
        side_effect_kind (None | str | Unset):
        target_entity_type (None | str | Unset): The type the action runs on: an operational type, whose records move
            through declared states, or a world type (a part, a vendor, a person), whose records have none. An action on a
            world type takes no allowed_source_states or resulting_state and never moves the target's own state; its effects
            can still update the record, link it, and move the state of a linked operational record.
    """

    adapter_config: None | OperationTypeUpdateAdapterConfigType0 | Unset = UNSET
    allowed_source_states: list[str] | None | Unset = UNSET
    approval_policy: None | OperationApprovalPolicy | Unset = UNSET
    description: None | str | Unset = UNSET
    display_name: None | str | Unset = UNSET
    effect_schema: None | OperationTypeUpdateEffectSchemaType0 | Unset = UNSET
    execution_adapter: None | str | Unset = UNSET
    parameter_schema: None | OperationTypeUpdateParameterSchemaType0 | Unset = UNSET
    resulting_state: None | str | Unset = UNSET
    side_effect_kind: None | str | Unset = UNSET
    target_entity_type: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.operation_approval_policy import OperationApprovalPolicy  # noqa: PLC0415
        from ..models.operation_type_update_adapter_config_type_0 import OperationTypeUpdateAdapterConfigType0  # noqa: PLC0415
        from ..models.operation_type_update_effect_schema_type_0 import OperationTypeUpdateEffectSchemaType0  # noqa: PLC0415
        from ..models.operation_type_update_parameter_schema_type_0 import OperationTypeUpdateParameterSchemaType0  # noqa: PLC0415

        adapter_config: dict[str, Any] | None | Unset
        if isinstance(self.adapter_config, Unset):
            adapter_config = UNSET
        elif isinstance(self.adapter_config, OperationTypeUpdateAdapterConfigType0):
            adapter_config = self.adapter_config.to_dict()
        else:
            adapter_config = self.adapter_config

        allowed_source_states: list[str] | None | Unset
        if isinstance(self.allowed_source_states, Unset):
            allowed_source_states = UNSET
        elif isinstance(self.allowed_source_states, list):
            allowed_source_states = self.allowed_source_states

        else:
            allowed_source_states = self.allowed_source_states

        approval_policy: dict[str, Any] | None | Unset
        if isinstance(self.approval_policy, Unset):
            approval_policy = UNSET
        elif isinstance(self.approval_policy, OperationApprovalPolicy):
            approval_policy = self.approval_policy.to_dict()
        else:
            approval_policy = self.approval_policy

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        display_name: None | str | Unset
        if isinstance(self.display_name, Unset):
            display_name = UNSET
        else:
            display_name = self.display_name

        effect_schema: dict[str, Any] | None | Unset
        if isinstance(self.effect_schema, Unset):
            effect_schema = UNSET
        elif isinstance(self.effect_schema, OperationTypeUpdateEffectSchemaType0):
            effect_schema = self.effect_schema.to_dict()
        else:
            effect_schema = self.effect_schema

        execution_adapter: None | str | Unset
        if isinstance(self.execution_adapter, Unset):
            execution_adapter = UNSET
        else:
            execution_adapter = self.execution_adapter

        parameter_schema: dict[str, Any] | None | Unset
        if isinstance(self.parameter_schema, Unset):
            parameter_schema = UNSET
        elif isinstance(self.parameter_schema, OperationTypeUpdateParameterSchemaType0):
            parameter_schema = self.parameter_schema.to_dict()
        else:
            parameter_schema = self.parameter_schema

        resulting_state: None | str | Unset
        if isinstance(self.resulting_state, Unset):
            resulting_state = UNSET
        else:
            resulting_state = self.resulting_state

        side_effect_kind: None | str | Unset
        if isinstance(self.side_effect_kind, Unset):
            side_effect_kind = UNSET
        else:
            side_effect_kind = self.side_effect_kind

        target_entity_type: None | str | Unset
        if isinstance(self.target_entity_type, Unset):
            target_entity_type = UNSET
        else:
            target_entity_type = self.target_entity_type

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if adapter_config is not UNSET:
            field_dict["adapter_config"] = adapter_config
        if allowed_source_states is not UNSET:
            field_dict["allowed_source_states"] = allowed_source_states
        if approval_policy is not UNSET:
            field_dict["approval_policy"] = approval_policy
        if description is not UNSET:
            field_dict["description"] = description
        if display_name is not UNSET:
            field_dict["display_name"] = display_name
        if effect_schema is not UNSET:
            field_dict["effect_schema"] = effect_schema
        if execution_adapter is not UNSET:
            field_dict["execution_adapter"] = execution_adapter
        if parameter_schema is not UNSET:
            field_dict["parameter_schema"] = parameter_schema
        if resulting_state is not UNSET:
            field_dict["resulting_state"] = resulting_state
        if side_effect_kind is not UNSET:
            field_dict["side_effect_kind"] = side_effect_kind
        if target_entity_type is not UNSET:
            field_dict["target_entity_type"] = target_entity_type

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.operation_approval_policy import OperationApprovalPolicy  # noqa: PLC0415
        from ..models.operation_type_update_adapter_config_type_0 import OperationTypeUpdateAdapterConfigType0  # noqa: PLC0415
        from ..models.operation_type_update_effect_schema_type_0 import OperationTypeUpdateEffectSchemaType0  # noqa: PLC0415
        from ..models.operation_type_update_parameter_schema_type_0 import OperationTypeUpdateParameterSchemaType0  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_adapter_config(data: object) -> None | OperationTypeUpdateAdapterConfigType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                adapter_config_type_0 = OperationTypeUpdateAdapterConfigType0.from_dict(data)

                return adapter_config_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | OperationTypeUpdateAdapterConfigType0 | Unset, data)

        adapter_config = _parse_adapter_config(d.pop("adapter_config", UNSET))

        def _parse_allowed_source_states(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                allowed_source_states_type_0 = cast(list[str], data)

                return allowed_source_states_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        allowed_source_states = _parse_allowed_source_states(d.pop("allowed_source_states", UNSET))

        def _parse_approval_policy(data: object) -> None | OperationApprovalPolicy | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                approval_policy_type_0 = OperationApprovalPolicy.from_dict(data)

                return approval_policy_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | OperationApprovalPolicy | Unset, data)

        approval_policy = _parse_approval_policy(d.pop("approval_policy", UNSET))

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        def _parse_display_name(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        display_name = _parse_display_name(d.pop("display_name", UNSET))

        def _parse_effect_schema(data: object) -> None | OperationTypeUpdateEffectSchemaType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                effect_schema_type_0 = OperationTypeUpdateEffectSchemaType0.from_dict(data)

                return effect_schema_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | OperationTypeUpdateEffectSchemaType0 | Unset, data)

        effect_schema = _parse_effect_schema(d.pop("effect_schema", UNSET))

        def _parse_execution_adapter(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        execution_adapter = _parse_execution_adapter(d.pop("execution_adapter", UNSET))

        def _parse_parameter_schema(data: object) -> None | OperationTypeUpdateParameterSchemaType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                parameter_schema_type_0 = OperationTypeUpdateParameterSchemaType0.from_dict(data)

                return parameter_schema_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | OperationTypeUpdateParameterSchemaType0 | Unset, data)

        parameter_schema = _parse_parameter_schema(d.pop("parameter_schema", UNSET))

        def _parse_resulting_state(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        resulting_state = _parse_resulting_state(d.pop("resulting_state", UNSET))

        def _parse_side_effect_kind(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        side_effect_kind = _parse_side_effect_kind(d.pop("side_effect_kind", UNSET))

        def _parse_target_entity_type(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        target_entity_type = _parse_target_entity_type(d.pop("target_entity_type", UNSET))

        operation_type_update = cls(
            adapter_config=adapter_config,
            allowed_source_states=allowed_source_states,
            approval_policy=approval_policy,
            description=description,
            display_name=display_name,
            effect_schema=effect_schema,
            execution_adapter=execution_adapter,
            parameter_schema=parameter_schema,
            resulting_state=resulting_state,
            side_effect_kind=side_effect_kind,
            target_entity_type=target_entity_type,
        )

        operation_type_update.additional_properties = d
        return operation_type_update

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
