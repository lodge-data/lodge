from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="OperationTypeCreateEffectSchema")


@_attrs_define
class OperationTypeCreateEffectSchema:
    """Graph writes: {} for none, or {'version': 1, 'effects': [{'kind': 'update_target_properties', 'properties':
    {'priority': 'high', 'note': {'parameter': 'note'}, 'closed_by': {'run': 'executed_by'}, 'closed_at': {'run':
    'executed_at'}, 'closed_by_name': {'run': 'executed_by_name'}}}, {'kind': 'create_relationship',
    'relationship_type': 'case_part', 'from_ref': 'target', 'to_ref': 'param:part_entity_id'}]}. Run bindings: id,
    proposed_by, approved_by, executed_by (user ids), proposed_at, approved_at, executed_at (ISO times), and
    proposed_by_name, approved_by_name, executed_by_name (the person's display name); each is null when the run has no
    such fact. create_entity can set state to a declared operational state, and upsert_related_entities takes state (one
    state for every item) or state_item_field (each item's own). Entity refs: target, entity:<id>, param:<parameter>,
    created:<ref>, linked:<relationship>, target_property_entity:<property>. update_entity, update_entity_state and the
    relationship effects also accept linked_all:<relationship> or param_all:<array parameter> (up to 1000 records, one
    side of a link) with optional exclude_refs, e.g. {'kind': 'create_relationship', 'relationship_type':
    'escalation_holds', 'from_ref': 'target', 'to_ref': 'param_all:job_ids'}. upsert_related_entities property bindings
    use {'item_field': 'name'} for each array item, and may also bind {'run': <field>} or {'now': true}; use direction
    'related_to_target' or 'target_to_related'. Add item_links to link each item to other existing records it names,
    e.g. {'relationship_type': 'reserves_part', 'entity_type': 'part', 'item_field': 'part_number', 'match': 'property',
    'match_property': 'part_number'} or match 'id' for an entity id. Property values bind {'parameter': '<name>'};
    {'target_property': '<name>'}, the target's live value when the action applies (keep it as the previous value so a
    restore action can write it back); {'run': '<field>'}; {'now': true}, the apply instant; {'target_entity_id': true};
    or {'operation_run_id': true}, the same as {'run': 'id'}. '$parameter' and template strings are invalid. Use real
    declared property, parameter, and relationship names. Unknown keys and unsupported effect kinds are rejected.

    """

    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        operation_type_create_effect_schema = cls()

        operation_type_create_effect_schema.additional_properties = d
        return operation_type_create_effect_schema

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
