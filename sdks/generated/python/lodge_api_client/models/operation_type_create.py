from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.operation_approval_policy import OperationApprovalPolicy
    from ..models.operation_type_create_adapter_config import OperationTypeCreateAdapterConfig
    from ..models.operation_type_create_effect_schema import OperationTypeCreateEffectSchema
    from ..models.operation_type_create_parameter_schema import OperationTypeCreateParameterSchema


T = TypeVar("T", bound="OperationTypeCreate")


@_attrs_define
class OperationTypeCreate:
    """
    Attributes:
        display_name (str):
        name (str):
        project_id (UUID):
        target_entity_type (str): The type the action runs on: an operational type, whose records move through declared
            states, or a world type (a part, a vendor, a person), whose records have none. An action on a world type takes
            no allowed_source_states or resulting_state and never moves the target's own state; its effects can still update
            the record, link it, and move the state of a linked operational record.
        adapter_config (OperationTypeCreateAdapterConfig | Unset):
        allowed_source_states (list[str] | Unset):
        approval_policy (OperationApprovalPolicy | Unset): Typed public fields for governed operation policy.

            Unknown fields remain round-trippable so tenant extensions do not break,
            while generated clients discover the policy keys enforced by Lodge.
        description (None | str | Unset):
        effect_schema (OperationTypeCreateEffectSchema | Unset): Graph writes: {} for none, or {'version': 1, 'effects':
            [{'kind': 'update_target_properties', 'properties': {'priority': 'high', 'note': {'parameter': 'note'},
            'closed_by': {'run': 'executed_by'}, 'closed_at': {'run': 'executed_at'}, 'closed_by_name': {'run':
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
        execution_adapter (str | Unset):  Default: 'noop'.
        parameter_schema (OperationTypeCreateParameterSchema | Unset):
        resulting_state (None | str | Unset):
        side_effect_kind (str | Unset):  Default: 'none'.
    """

    display_name: str
    name: str
    project_id: UUID
    target_entity_type: str
    adapter_config: OperationTypeCreateAdapterConfig | Unset = UNSET
    allowed_source_states: list[str] | Unset = UNSET
    approval_policy: OperationApprovalPolicy | Unset = UNSET
    description: None | str | Unset = UNSET
    effect_schema: OperationTypeCreateEffectSchema | Unset = UNSET
    execution_adapter: str | Unset = "noop"
    parameter_schema: OperationTypeCreateParameterSchema | Unset = UNSET
    resulting_state: None | str | Unset = UNSET
    side_effect_kind: str | Unset = "none"
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        display_name = self.display_name

        name = self.name

        project_id = str(self.project_id)

        target_entity_type = self.target_entity_type

        adapter_config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.adapter_config, Unset):
            adapter_config = self.adapter_config.to_dict()

        allowed_source_states: list[str] | Unset = UNSET
        if not isinstance(self.allowed_source_states, Unset):
            allowed_source_states = self.allowed_source_states

        approval_policy: dict[str, Any] | Unset = UNSET
        if not isinstance(self.approval_policy, Unset):
            approval_policy = self.approval_policy.to_dict()

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        effect_schema: dict[str, Any] | Unset = UNSET
        if not isinstance(self.effect_schema, Unset):
            effect_schema = self.effect_schema.to_dict()

        execution_adapter = self.execution_adapter

        parameter_schema: dict[str, Any] | Unset = UNSET
        if not isinstance(self.parameter_schema, Unset):
            parameter_schema = self.parameter_schema.to_dict()

        resulting_state: None | str | Unset
        if isinstance(self.resulting_state, Unset):
            resulting_state = UNSET
        else:
            resulting_state = self.resulting_state

        side_effect_kind = self.side_effect_kind

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "display_name": display_name,
                "name": name,
                "project_id": project_id,
                "target_entity_type": target_entity_type,
            }
        )
        if adapter_config is not UNSET:
            field_dict["adapter_config"] = adapter_config
        if allowed_source_states is not UNSET:
            field_dict["allowed_source_states"] = allowed_source_states
        if approval_policy is not UNSET:
            field_dict["approval_policy"] = approval_policy
        if description is not UNSET:
            field_dict["description"] = description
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

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.operation_approval_policy import OperationApprovalPolicy  # noqa: PLC0415
        from ..models.operation_type_create_adapter_config import OperationTypeCreateAdapterConfig  # noqa: PLC0415
        from ..models.operation_type_create_effect_schema import OperationTypeCreateEffectSchema  # noqa: PLC0415
        from ..models.operation_type_create_parameter_schema import OperationTypeCreateParameterSchema  # noqa: PLC0415

        d = dict(src_dict)
        display_name = d.pop("display_name")

        name = d.pop("name")

        project_id = UUID(d.pop("project_id"))

        target_entity_type = d.pop("target_entity_type")

        _adapter_config = d.pop("adapter_config", UNSET)
        adapter_config: OperationTypeCreateAdapterConfig | Unset
        if isinstance(_adapter_config, Unset):
            adapter_config = UNSET
        else:
            adapter_config = OperationTypeCreateAdapterConfig.from_dict(_adapter_config)

        allowed_source_states = cast(list[str], d.pop("allowed_source_states", UNSET))

        _approval_policy = d.pop("approval_policy", UNSET)
        approval_policy: OperationApprovalPolicy | Unset
        if isinstance(_approval_policy, Unset):
            approval_policy = UNSET
        else:
            approval_policy = OperationApprovalPolicy.from_dict(_approval_policy)

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        _effect_schema = d.pop("effect_schema", UNSET)
        effect_schema: OperationTypeCreateEffectSchema | Unset
        if isinstance(_effect_schema, Unset):
            effect_schema = UNSET
        else:
            effect_schema = OperationTypeCreateEffectSchema.from_dict(_effect_schema)

        execution_adapter = d.pop("execution_adapter", UNSET)

        _parameter_schema = d.pop("parameter_schema", UNSET)
        parameter_schema: OperationTypeCreateParameterSchema | Unset
        if isinstance(_parameter_schema, Unset):
            parameter_schema = UNSET
        else:
            parameter_schema = OperationTypeCreateParameterSchema.from_dict(_parameter_schema)

        def _parse_resulting_state(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        resulting_state = _parse_resulting_state(d.pop("resulting_state", UNSET))

        side_effect_kind = d.pop("side_effect_kind", UNSET)

        operation_type_create = cls(
            display_name=display_name,
            name=name,
            project_id=project_id,
            target_entity_type=target_entity_type,
            adapter_config=adapter_config,
            allowed_source_states=allowed_source_states,
            approval_policy=approval_policy,
            description=description,
            effect_schema=effect_schema,
            execution_adapter=execution_adapter,
            parameter_schema=parameter_schema,
            resulting_state=resulting_state,
            side_effect_kind=side_effect_kind,
        )

        operation_type_create.additional_properties = d
        return operation_type_create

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
