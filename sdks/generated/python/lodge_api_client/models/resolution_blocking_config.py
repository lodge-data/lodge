from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.resolution_blocking_config_blocking_rules_type_0_item import (
    ResolutionBlockingConfigBlockingRulesType0Item,
)
from ..types import UNSET, Unset

T = TypeVar("T", bound="ResolutionBlockingConfig")


@_attrs_define
class ResolutionBlockingConfig:
    """How candidate pairs are generated before they are adjudicated.

    Attributes:
        allow_sql_only_blocking (bool | None | Unset): Accept exact-name and weak-identifier blocking only.
        blocking_rules (list[ResolutionBlockingConfigBlockingRulesType0Item] | None | Unset): Candidate lanes.
            canonical_name_normalized pairs identical normalized names; weak_identifier pairs shared weak identifiers;
            name_trigram pairs each entity with up to name_trigram_top_k names at or above name_trigram_threshold pg_trgm
            similarity (fuzzy, no embeddings); name_abbreviation pairs a one-word name with the full names whose initials,
            first word or first-word prefix it is ("LM" and Lena Morrow) for review; embedding_ann pairs nearest neighbours
            from the configured embedder. Without embedding_ann or name_trigram, a probabilistic contract needs
            allow_sql_only_blocking. When an embedder is configured, embedding_ann is added automatically.
        blocking_shards (int | None | Unset):
        embedding_max_distance (float | None | Unset):
        embedding_model_version (None | str | Unset): Required with embedding_ann: the encoder version that wrote the
            embeddings.
        embedding_top_k (int | None | Unset):
        max_block_size (int | None | Unset): Blocks larger than this generate no pairs. Default 200, ceiling 1000.
        max_candidate_pairs (int | None | Unset): Pairs scored per batch (memory bound, not coverage). Default 100,000.
        name_abbreviation_top_k (int | None | Unset): Full names kept per one-word name by name_abbreviation. Default 5.
        name_trigram_batch_size (int | None | Unset): Entities searched per name_trigram batch (one checkpoint each).
            Default 2,000.
        name_trigram_threshold (float | None | Unset): Similarity floor for name_trigram. Default 0.5.
        name_trigram_top_k (int | None | Unset): Most similar names kept per entity by name_trigram. Default 5.
    """

    allow_sql_only_blocking: bool | None | Unset = UNSET
    blocking_rules: list[ResolutionBlockingConfigBlockingRulesType0Item] | None | Unset = UNSET
    blocking_shards: int | None | Unset = UNSET
    embedding_max_distance: float | None | Unset = UNSET
    embedding_model_version: None | str | Unset = UNSET
    embedding_top_k: int | None | Unset = UNSET
    max_block_size: int | None | Unset = UNSET
    max_candidate_pairs: int | None | Unset = UNSET
    name_abbreviation_top_k: int | None | Unset = UNSET
    name_trigram_batch_size: int | None | Unset = UNSET
    name_trigram_threshold: float | None | Unset = UNSET
    name_trigram_top_k: int | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        allow_sql_only_blocking: bool | None | Unset
        if isinstance(self.allow_sql_only_blocking, Unset):
            allow_sql_only_blocking = UNSET
        else:
            allow_sql_only_blocking = self.allow_sql_only_blocking

        blocking_rules: list[str] | None | Unset
        if isinstance(self.blocking_rules, Unset):
            blocking_rules = UNSET
        elif isinstance(self.blocking_rules, list):
            blocking_rules = []
            for blocking_rules_type_0_item_data in self.blocking_rules:
                blocking_rules_type_0_item = blocking_rules_type_0_item_data.value
                blocking_rules.append(blocking_rules_type_0_item)

        else:
            blocking_rules = self.blocking_rules

        blocking_shards: int | None | Unset
        if isinstance(self.blocking_shards, Unset):
            blocking_shards = UNSET
        else:
            blocking_shards = self.blocking_shards

        embedding_max_distance: float | None | Unset
        if isinstance(self.embedding_max_distance, Unset):
            embedding_max_distance = UNSET
        else:
            embedding_max_distance = self.embedding_max_distance

        embedding_model_version: None | str | Unset
        if isinstance(self.embedding_model_version, Unset):
            embedding_model_version = UNSET
        else:
            embedding_model_version = self.embedding_model_version

        embedding_top_k: int | None | Unset
        if isinstance(self.embedding_top_k, Unset):
            embedding_top_k = UNSET
        else:
            embedding_top_k = self.embedding_top_k

        max_block_size: int | None | Unset
        if isinstance(self.max_block_size, Unset):
            max_block_size = UNSET
        else:
            max_block_size = self.max_block_size

        max_candidate_pairs: int | None | Unset
        if isinstance(self.max_candidate_pairs, Unset):
            max_candidate_pairs = UNSET
        else:
            max_candidate_pairs = self.max_candidate_pairs

        name_abbreviation_top_k: int | None | Unset
        if isinstance(self.name_abbreviation_top_k, Unset):
            name_abbreviation_top_k = UNSET
        else:
            name_abbreviation_top_k = self.name_abbreviation_top_k

        name_trigram_batch_size: int | None | Unset
        if isinstance(self.name_trigram_batch_size, Unset):
            name_trigram_batch_size = UNSET
        else:
            name_trigram_batch_size = self.name_trigram_batch_size

        name_trigram_threshold: float | None | Unset
        if isinstance(self.name_trigram_threshold, Unset):
            name_trigram_threshold = UNSET
        else:
            name_trigram_threshold = self.name_trigram_threshold

        name_trigram_top_k: int | None | Unset
        if isinstance(self.name_trigram_top_k, Unset):
            name_trigram_top_k = UNSET
        else:
            name_trigram_top_k = self.name_trigram_top_k

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if allow_sql_only_blocking is not UNSET:
            field_dict["allow_sql_only_blocking"] = allow_sql_only_blocking
        if blocking_rules is not UNSET:
            field_dict["blocking_rules"] = blocking_rules
        if blocking_shards is not UNSET:
            field_dict["blocking_shards"] = blocking_shards
        if embedding_max_distance is not UNSET:
            field_dict["embedding_max_distance"] = embedding_max_distance
        if embedding_model_version is not UNSET:
            field_dict["embedding_model_version"] = embedding_model_version
        if embedding_top_k is not UNSET:
            field_dict["embedding_top_k"] = embedding_top_k
        if max_block_size is not UNSET:
            field_dict["max_block_size"] = max_block_size
        if max_candidate_pairs is not UNSET:
            field_dict["max_candidate_pairs"] = max_candidate_pairs
        if name_abbreviation_top_k is not UNSET:
            field_dict["name_abbreviation_top_k"] = name_abbreviation_top_k
        if name_trigram_batch_size is not UNSET:
            field_dict["name_trigram_batch_size"] = name_trigram_batch_size
        if name_trigram_threshold is not UNSET:
            field_dict["name_trigram_threshold"] = name_trigram_threshold
        if name_trigram_top_k is not UNSET:
            field_dict["name_trigram_top_k"] = name_trigram_top_k

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_allow_sql_only_blocking(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        allow_sql_only_blocking = _parse_allow_sql_only_blocking(d.pop("allow_sql_only_blocking", UNSET))

        def _parse_blocking_rules(data: object) -> list[ResolutionBlockingConfigBlockingRulesType0Item] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                blocking_rules_type_0 = []
                _blocking_rules_type_0 = data
                for blocking_rules_type_0_item_data in _blocking_rules_type_0:
                    blocking_rules_type_0_item = ResolutionBlockingConfigBlockingRulesType0Item(
                        blocking_rules_type_0_item_data
                    )

                    blocking_rules_type_0.append(blocking_rules_type_0_item)

                return blocking_rules_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[ResolutionBlockingConfigBlockingRulesType0Item] | None | Unset, data)

        blocking_rules = _parse_blocking_rules(d.pop("blocking_rules", UNSET))

        def _parse_blocking_shards(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        blocking_shards = _parse_blocking_shards(d.pop("blocking_shards", UNSET))

        def _parse_embedding_max_distance(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        embedding_max_distance = _parse_embedding_max_distance(d.pop("embedding_max_distance", UNSET))

        def _parse_embedding_model_version(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        embedding_model_version = _parse_embedding_model_version(d.pop("embedding_model_version", UNSET))

        def _parse_embedding_top_k(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        embedding_top_k = _parse_embedding_top_k(d.pop("embedding_top_k", UNSET))

        def _parse_max_block_size(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        max_block_size = _parse_max_block_size(d.pop("max_block_size", UNSET))

        def _parse_max_candidate_pairs(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        max_candidate_pairs = _parse_max_candidate_pairs(d.pop("max_candidate_pairs", UNSET))

        def _parse_name_abbreviation_top_k(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        name_abbreviation_top_k = _parse_name_abbreviation_top_k(d.pop("name_abbreviation_top_k", UNSET))

        def _parse_name_trigram_batch_size(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        name_trigram_batch_size = _parse_name_trigram_batch_size(d.pop("name_trigram_batch_size", UNSET))

        def _parse_name_trigram_threshold(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        name_trigram_threshold = _parse_name_trigram_threshold(d.pop("name_trigram_threshold", UNSET))

        def _parse_name_trigram_top_k(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        name_trigram_top_k = _parse_name_trigram_top_k(d.pop("name_trigram_top_k", UNSET))

        resolution_blocking_config = cls(
            allow_sql_only_blocking=allow_sql_only_blocking,
            blocking_rules=blocking_rules,
            blocking_shards=blocking_shards,
            embedding_max_distance=embedding_max_distance,
            embedding_model_version=embedding_model_version,
            embedding_top_k=embedding_top_k,
            max_block_size=max_block_size,
            max_candidate_pairs=max_candidate_pairs,
            name_abbreviation_top_k=name_abbreviation_top_k,
            name_trigram_batch_size=name_trigram_batch_size,
            name_trigram_threshold=name_trigram_threshold,
            name_trigram_top_k=name_trigram_top_k,
        )

        resolution_blocking_config.additional_properties = d
        return resolution_blocking_config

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
