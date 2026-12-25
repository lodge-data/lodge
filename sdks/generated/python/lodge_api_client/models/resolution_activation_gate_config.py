from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

T = TypeVar("T", bound="ResolutionActivationGateConfig")


@_attrs_define
class ResolutionActivationGateConfig:
    """Checks that must pass before a run's merges are activated.

    Attributes:
        enabled (bool | None | Unset): Non-disabled contracts cannot turn the gate off.
        fail_on_candidate_truncation (bool | None | Unset):
        max_candidate_pairs_considered (int | None | Unset):
        max_divergent_composite_key_blocks (int | None | Unset):
        max_divergent_duplicate_block_size (int | None | Unset):
        max_duplicate_block_size (int | None | Unset):
        max_hard_identifier_conflicts (int | None | Unset):
        source_definition_required (bool | None | Unset):
    """

    enabled: bool | None | Unset = UNSET
    fail_on_candidate_truncation: bool | None | Unset = UNSET
    max_candidate_pairs_considered: int | None | Unset = UNSET
    max_divergent_composite_key_blocks: int | None | Unset = UNSET
    max_divergent_duplicate_block_size: int | None | Unset = UNSET
    max_duplicate_block_size: int | None | Unset = UNSET
    max_hard_identifier_conflicts: int | None | Unset = UNSET
    source_definition_required: bool | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        enabled: bool | None | Unset
        if isinstance(self.enabled, Unset):
            enabled = UNSET
        else:
            enabled = self.enabled

        fail_on_candidate_truncation: bool | None | Unset
        if isinstance(self.fail_on_candidate_truncation, Unset):
            fail_on_candidate_truncation = UNSET
        else:
            fail_on_candidate_truncation = self.fail_on_candidate_truncation

        max_candidate_pairs_considered: int | None | Unset
        if isinstance(self.max_candidate_pairs_considered, Unset):
            max_candidate_pairs_considered = UNSET
        else:
            max_candidate_pairs_considered = self.max_candidate_pairs_considered

        max_divergent_composite_key_blocks: int | None | Unset
        if isinstance(self.max_divergent_composite_key_blocks, Unset):
            max_divergent_composite_key_blocks = UNSET
        else:
            max_divergent_composite_key_blocks = self.max_divergent_composite_key_blocks

        max_divergent_duplicate_block_size: int | None | Unset
        if isinstance(self.max_divergent_duplicate_block_size, Unset):
            max_divergent_duplicate_block_size = UNSET
        else:
            max_divergent_duplicate_block_size = self.max_divergent_duplicate_block_size

        max_duplicate_block_size: int | None | Unset
        if isinstance(self.max_duplicate_block_size, Unset):
            max_duplicate_block_size = UNSET
        else:
            max_duplicate_block_size = self.max_duplicate_block_size

        max_hard_identifier_conflicts: int | None | Unset
        if isinstance(self.max_hard_identifier_conflicts, Unset):
            max_hard_identifier_conflicts = UNSET
        else:
            max_hard_identifier_conflicts = self.max_hard_identifier_conflicts

        source_definition_required: bool | None | Unset
        if isinstance(self.source_definition_required, Unset):
            source_definition_required = UNSET
        else:
            source_definition_required = self.source_definition_required

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if enabled is not UNSET:
            field_dict["enabled"] = enabled
        if fail_on_candidate_truncation is not UNSET:
            field_dict["fail_on_candidate_truncation"] = fail_on_candidate_truncation
        if max_candidate_pairs_considered is not UNSET:
            field_dict["max_candidate_pairs_considered"] = max_candidate_pairs_considered
        if max_divergent_composite_key_blocks is not UNSET:
            field_dict["max_divergent_composite_key_blocks"] = max_divergent_composite_key_blocks
        if max_divergent_duplicate_block_size is not UNSET:
            field_dict["max_divergent_duplicate_block_size"] = max_divergent_duplicate_block_size
        if max_duplicate_block_size is not UNSET:
            field_dict["max_duplicate_block_size"] = max_duplicate_block_size
        if max_hard_identifier_conflicts is not UNSET:
            field_dict["max_hard_identifier_conflicts"] = max_hard_identifier_conflicts
        if source_definition_required is not UNSET:
            field_dict["source_definition_required"] = source_definition_required

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_enabled(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        enabled = _parse_enabled(d.pop("enabled", UNSET))

        def _parse_fail_on_candidate_truncation(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        fail_on_candidate_truncation = _parse_fail_on_candidate_truncation(d.pop("fail_on_candidate_truncation", UNSET))

        def _parse_max_candidate_pairs_considered(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        max_candidate_pairs_considered = _parse_max_candidate_pairs_considered(
            d.pop("max_candidate_pairs_considered", UNSET)
        )

        def _parse_max_divergent_composite_key_blocks(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        max_divergent_composite_key_blocks = _parse_max_divergent_composite_key_blocks(
            d.pop("max_divergent_composite_key_blocks", UNSET)
        )

        def _parse_max_divergent_duplicate_block_size(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        max_divergent_duplicate_block_size = _parse_max_divergent_duplicate_block_size(
            d.pop("max_divergent_duplicate_block_size", UNSET)
        )

        def _parse_max_duplicate_block_size(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        max_duplicate_block_size = _parse_max_duplicate_block_size(d.pop("max_duplicate_block_size", UNSET))

        def _parse_max_hard_identifier_conflicts(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        max_hard_identifier_conflicts = _parse_max_hard_identifier_conflicts(
            d.pop("max_hard_identifier_conflicts", UNSET)
        )

        def _parse_source_definition_required(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        source_definition_required = _parse_source_definition_required(d.pop("source_definition_required", UNSET))

        resolution_activation_gate_config = cls(
            enabled=enabled,
            fail_on_candidate_truncation=fail_on_candidate_truncation,
            max_candidate_pairs_considered=max_candidate_pairs_considered,
            max_divergent_composite_key_blocks=max_divergent_composite_key_blocks,
            max_divergent_duplicate_block_size=max_divergent_duplicate_block_size,
            max_duplicate_block_size=max_duplicate_block_size,
            max_hard_identifier_conflicts=max_hard_identifier_conflicts,
            source_definition_required=source_definition_required,
        )

        resolution_activation_gate_config.additional_properties = d
        return resolution_activation_gate_config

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
