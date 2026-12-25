from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.entity_resolution_contract_update_review_mode_type_0 import EntityResolutionContractUpdateReviewModeType0
from ..models.entity_resolution_contract_update_strategy_type_0 import EntityResolutionContractUpdateStrategyType0
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_resolution_contract_update_cluster_validation_policy_type_0 import (
        EntityResolutionContractUpdateClusterValidationPolicyType0,
    )
    from ..models.entity_resolution_contract_update_identifier_role_config_type_0 import (
        EntityResolutionContractUpdateIdentifierRoleConfigType0,
    )
    from ..models.entity_resolution_contract_update_metadata_json_type_0 import (
        EntityResolutionContractUpdateMetadataJsonType0,
    )
    from ..models.entity_resolution_contract_update_splink_comparison_config_type_0 import (
        EntityResolutionContractUpdateSplinkComparisonConfigType0,
    )
    from ..models.entity_resolution_contract_update_survivorship_policy_type_0 import (
        EntityResolutionContractUpdateSurvivorshipPolicyType0,
    )
    from ..models.resolution_activation_gate_config import ResolutionActivationGateConfig
    from ..models.resolution_blocking_config import ResolutionBlockingConfig
    from ..models.resolution_candidate_storage_policy import ResolutionCandidateStoragePolicy
    from ..models.resolution_cannot_link_rule import ResolutionCannotLinkRule
    from ..models.resolution_composite_key_config import ResolutionCompositeKeyConfig


T = TypeVar("T", bound="EntityResolutionContractUpdate")


@_attrs_define
class EntityResolutionContractUpdate:
    """
    Attributes:
        activation_gate_config (None | ResolutionActivationGateConfig | Unset):
        auto_apply_confidence (float | None | Unset):
        candidate_storage_policy (None | ResolutionCandidateStoragePolicy | Unset):
        cannot_link_rules (list[ResolutionCannotLinkRule] | None | Unset):
        cluster_validation_policy (EntityResolutionContractUpdateClusterValidationPolicyType0 | None | Unset):
        composite_key_config (None | ResolutionCompositeKeyConfig | Unset): Deterministic identity keys: entities whose
            values agree on every component of a key merge. Use scope project for values every source shares (email,
            national ID, name plus birth date), so the same entity matches across source tables; use source_asset for row
            IDs that only mean something inside one table. The scope defaults to project unless a component is per-source.
            See docs entity-resolution-runtime.md, Composite keys. Replaces the stored config when set.
        enabled (bool | None | Unset):
        hard_identifier_namespaces (list[str] | None | Unset):
        identifier_role_config (EntityResolutionContractUpdateIdentifierRoleConfigType0 | None | Unset):
        metadata_json (EntityResolutionContractUpdateMetadataJsonType0 | None | Unset):
        qa_sample_size (int | None | Unset):
        resolution_profile (None | str | Unset):
        review_mode (EntityResolutionContractUpdateReviewModeType0 | None | Unset):
        splink_blocking_config (None | ResolutionBlockingConfig | Unset): Replaces the stored blocking config when set.
        splink_comparison_config (EntityResolutionContractUpdateSplinkComparisonConfigType0 | None | Unset): Stored with
            the contract; current adjudicators do not read it.
        strategy (EntityResolutionContractUpdateStrategyType0 | None | Unset): disabled finds nothing;
            deterministic_only merges on hard identifiers, entity-unique composite keys, and approved name rules;
            probabilistic_auto also blocks candidate pairs and needs an adjudicator (served M3 or a configured chat agent
            for the LLM judge). Contracts Lodge creates implicitly, when a run names only entity_type_name or after
            materialization, are disabled unless the type has a built-in hard identifier namespace.
        survivorship_policy (EntityResolutionContractUpdateSurvivorshipPolicyType0 | None | Unset):
        weak_identifier_namespaces (list[str] | None | Unset):
    """

    activation_gate_config: None | ResolutionActivationGateConfig | Unset = UNSET
    auto_apply_confidence: float | None | Unset = UNSET
    candidate_storage_policy: None | ResolutionCandidateStoragePolicy | Unset = UNSET
    cannot_link_rules: list[ResolutionCannotLinkRule] | None | Unset = UNSET
    cluster_validation_policy: EntityResolutionContractUpdateClusterValidationPolicyType0 | None | Unset = UNSET
    composite_key_config: None | ResolutionCompositeKeyConfig | Unset = UNSET
    enabled: bool | None | Unset = UNSET
    hard_identifier_namespaces: list[str] | None | Unset = UNSET
    identifier_role_config: EntityResolutionContractUpdateIdentifierRoleConfigType0 | None | Unset = UNSET
    metadata_json: EntityResolutionContractUpdateMetadataJsonType0 | None | Unset = UNSET
    qa_sample_size: int | None | Unset = UNSET
    resolution_profile: None | str | Unset = UNSET
    review_mode: EntityResolutionContractUpdateReviewModeType0 | None | Unset = UNSET
    splink_blocking_config: None | ResolutionBlockingConfig | Unset = UNSET
    splink_comparison_config: EntityResolutionContractUpdateSplinkComparisonConfigType0 | None | Unset = UNSET
    strategy: EntityResolutionContractUpdateStrategyType0 | None | Unset = UNSET
    survivorship_policy: EntityResolutionContractUpdateSurvivorshipPolicyType0 | None | Unset = UNSET
    weak_identifier_namespaces: list[str] | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.entity_resolution_contract_update_cluster_validation_policy_type_0 import (
            EntityResolutionContractUpdateClusterValidationPolicyType0,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_update_identifier_role_config_type_0 import (
            EntityResolutionContractUpdateIdentifierRoleConfigType0,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_update_metadata_json_type_0 import (
            EntityResolutionContractUpdateMetadataJsonType0,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_update_splink_comparison_config_type_0 import (
            EntityResolutionContractUpdateSplinkComparisonConfigType0,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_update_survivorship_policy_type_0 import (
            EntityResolutionContractUpdateSurvivorshipPolicyType0,  # noqa: PLC0415
        )
        from ..models.resolution_activation_gate_config import ResolutionActivationGateConfig  # noqa: PLC0415
        from ..models.resolution_blocking_config import ResolutionBlockingConfig  # noqa: PLC0415
        from ..models.resolution_candidate_storage_policy import ResolutionCandidateStoragePolicy  # noqa: PLC0415
        from ..models.resolution_composite_key_config import ResolutionCompositeKeyConfig  # noqa: PLC0415

        activation_gate_config: dict[str, Any] | None | Unset
        if isinstance(self.activation_gate_config, Unset):
            activation_gate_config = UNSET
        elif isinstance(self.activation_gate_config, ResolutionActivationGateConfig):
            activation_gate_config = self.activation_gate_config.to_dict()
        else:
            activation_gate_config = self.activation_gate_config

        auto_apply_confidence: float | None | Unset
        if isinstance(self.auto_apply_confidence, Unset):
            auto_apply_confidence = UNSET
        else:
            auto_apply_confidence = self.auto_apply_confidence

        candidate_storage_policy: dict[str, Any] | None | Unset
        if isinstance(self.candidate_storage_policy, Unset):
            candidate_storage_policy = UNSET
        elif isinstance(self.candidate_storage_policy, ResolutionCandidateStoragePolicy):
            candidate_storage_policy = self.candidate_storage_policy.to_dict()
        else:
            candidate_storage_policy = self.candidate_storage_policy

        cannot_link_rules: list[dict[str, Any]] | None | Unset
        if isinstance(self.cannot_link_rules, Unset):
            cannot_link_rules = UNSET
        elif isinstance(self.cannot_link_rules, list):
            cannot_link_rules = []
            for cannot_link_rules_type_0_item_data in self.cannot_link_rules:
                cannot_link_rules_type_0_item = cannot_link_rules_type_0_item_data.to_dict()
                cannot_link_rules.append(cannot_link_rules_type_0_item)

        else:
            cannot_link_rules = self.cannot_link_rules

        cluster_validation_policy: dict[str, Any] | None | Unset
        if isinstance(self.cluster_validation_policy, Unset):
            cluster_validation_policy = UNSET
        elif isinstance(self.cluster_validation_policy, EntityResolutionContractUpdateClusterValidationPolicyType0):
            cluster_validation_policy = self.cluster_validation_policy.to_dict()
        else:
            cluster_validation_policy = self.cluster_validation_policy

        composite_key_config: dict[str, Any] | None | Unset
        if isinstance(self.composite_key_config, Unset):
            composite_key_config = UNSET
        elif isinstance(self.composite_key_config, ResolutionCompositeKeyConfig):
            composite_key_config = self.composite_key_config.to_dict()
        else:
            composite_key_config = self.composite_key_config

        enabled: bool | None | Unset
        if isinstance(self.enabled, Unset):
            enabled = UNSET
        else:
            enabled = self.enabled

        hard_identifier_namespaces: list[str] | None | Unset
        if isinstance(self.hard_identifier_namespaces, Unset):
            hard_identifier_namespaces = UNSET
        elif isinstance(self.hard_identifier_namespaces, list):
            hard_identifier_namespaces = self.hard_identifier_namespaces

        else:
            hard_identifier_namespaces = self.hard_identifier_namespaces

        identifier_role_config: dict[str, Any] | None | Unset
        if isinstance(self.identifier_role_config, Unset):
            identifier_role_config = UNSET
        elif isinstance(self.identifier_role_config, EntityResolutionContractUpdateIdentifierRoleConfigType0):
            identifier_role_config = self.identifier_role_config.to_dict()
        else:
            identifier_role_config = self.identifier_role_config

        metadata_json: dict[str, Any] | None | Unset
        if isinstance(self.metadata_json, Unset):
            metadata_json = UNSET
        elif isinstance(self.metadata_json, EntityResolutionContractUpdateMetadataJsonType0):
            metadata_json = self.metadata_json.to_dict()
        else:
            metadata_json = self.metadata_json

        qa_sample_size: int | None | Unset
        if isinstance(self.qa_sample_size, Unset):
            qa_sample_size = UNSET
        else:
            qa_sample_size = self.qa_sample_size

        resolution_profile: None | str | Unset
        if isinstance(self.resolution_profile, Unset):
            resolution_profile = UNSET
        else:
            resolution_profile = self.resolution_profile

        review_mode: None | str | Unset
        if isinstance(self.review_mode, Unset):
            review_mode = UNSET
        elif isinstance(self.review_mode, EntityResolutionContractUpdateReviewModeType0):
            review_mode = self.review_mode.value
        else:
            review_mode = self.review_mode

        splink_blocking_config: dict[str, Any] | None | Unset
        if isinstance(self.splink_blocking_config, Unset):
            splink_blocking_config = UNSET
        elif isinstance(self.splink_blocking_config, ResolutionBlockingConfig):
            splink_blocking_config = self.splink_blocking_config.to_dict()
        else:
            splink_blocking_config = self.splink_blocking_config

        splink_comparison_config: dict[str, Any] | None | Unset
        if isinstance(self.splink_comparison_config, Unset):
            splink_comparison_config = UNSET
        elif isinstance(self.splink_comparison_config, EntityResolutionContractUpdateSplinkComparisonConfigType0):
            splink_comparison_config = self.splink_comparison_config.to_dict()
        else:
            splink_comparison_config = self.splink_comparison_config

        strategy: None | str | Unset
        if isinstance(self.strategy, Unset):
            strategy = UNSET
        elif isinstance(self.strategy, EntityResolutionContractUpdateStrategyType0):
            strategy = self.strategy.value
        else:
            strategy = self.strategy

        survivorship_policy: dict[str, Any] | None | Unset
        if isinstance(self.survivorship_policy, Unset):
            survivorship_policy = UNSET
        elif isinstance(self.survivorship_policy, EntityResolutionContractUpdateSurvivorshipPolicyType0):
            survivorship_policy = self.survivorship_policy.to_dict()
        else:
            survivorship_policy = self.survivorship_policy

        weak_identifier_namespaces: list[str] | None | Unset
        if isinstance(self.weak_identifier_namespaces, Unset):
            weak_identifier_namespaces = UNSET
        elif isinstance(self.weak_identifier_namespaces, list):
            weak_identifier_namespaces = self.weak_identifier_namespaces

        else:
            weak_identifier_namespaces = self.weak_identifier_namespaces

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update({})
        if activation_gate_config is not UNSET:
            field_dict["activation_gate_config"] = activation_gate_config
        if auto_apply_confidence is not UNSET:
            field_dict["auto_apply_confidence"] = auto_apply_confidence
        if candidate_storage_policy is not UNSET:
            field_dict["candidate_storage_policy"] = candidate_storage_policy
        if cannot_link_rules is not UNSET:
            field_dict["cannot_link_rules"] = cannot_link_rules
        if cluster_validation_policy is not UNSET:
            field_dict["cluster_validation_policy"] = cluster_validation_policy
        if composite_key_config is not UNSET:
            field_dict["composite_key_config"] = composite_key_config
        if enabled is not UNSET:
            field_dict["enabled"] = enabled
        if hard_identifier_namespaces is not UNSET:
            field_dict["hard_identifier_namespaces"] = hard_identifier_namespaces
        if identifier_role_config is not UNSET:
            field_dict["identifier_role_config"] = identifier_role_config
        if metadata_json is not UNSET:
            field_dict["metadata_json"] = metadata_json
        if qa_sample_size is not UNSET:
            field_dict["qa_sample_size"] = qa_sample_size
        if resolution_profile is not UNSET:
            field_dict["resolution_profile"] = resolution_profile
        if review_mode is not UNSET:
            field_dict["review_mode"] = review_mode
        if splink_blocking_config is not UNSET:
            field_dict["splink_blocking_config"] = splink_blocking_config
        if splink_comparison_config is not UNSET:
            field_dict["splink_comparison_config"] = splink_comparison_config
        if strategy is not UNSET:
            field_dict["strategy"] = strategy
        if survivorship_policy is not UNSET:
            field_dict["survivorship_policy"] = survivorship_policy
        if weak_identifier_namespaces is not UNSET:
            field_dict["weak_identifier_namespaces"] = weak_identifier_namespaces

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_resolution_contract_update_cluster_validation_policy_type_0 import (
            EntityResolutionContractUpdateClusterValidationPolicyType0,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_update_identifier_role_config_type_0 import (
            EntityResolutionContractUpdateIdentifierRoleConfigType0,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_update_metadata_json_type_0 import (
            EntityResolutionContractUpdateMetadataJsonType0,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_update_splink_comparison_config_type_0 import (
            EntityResolutionContractUpdateSplinkComparisonConfigType0,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_update_survivorship_policy_type_0 import (
            EntityResolutionContractUpdateSurvivorshipPolicyType0,  # noqa: PLC0415
        )
        from ..models.resolution_activation_gate_config import ResolutionActivationGateConfig  # noqa: PLC0415
        from ..models.resolution_blocking_config import ResolutionBlockingConfig  # noqa: PLC0415
        from ..models.resolution_candidate_storage_policy import ResolutionCandidateStoragePolicy  # noqa: PLC0415
        from ..models.resolution_cannot_link_rule import ResolutionCannotLinkRule  # noqa: PLC0415
        from ..models.resolution_composite_key_config import ResolutionCompositeKeyConfig  # noqa: PLC0415

        d = dict(src_dict)

        def _parse_activation_gate_config(data: object) -> None | ResolutionActivationGateConfig | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                activation_gate_config_type_0 = ResolutionActivationGateConfig.from_dict(data)

                return activation_gate_config_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ResolutionActivationGateConfig | Unset, data)

        activation_gate_config = _parse_activation_gate_config(d.pop("activation_gate_config", UNSET))

        def _parse_auto_apply_confidence(data: object) -> float | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(float | None | Unset, data)

        auto_apply_confidence = _parse_auto_apply_confidence(d.pop("auto_apply_confidence", UNSET))

        def _parse_candidate_storage_policy(data: object) -> None | ResolutionCandidateStoragePolicy | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                candidate_storage_policy_type_0 = ResolutionCandidateStoragePolicy.from_dict(data)

                return candidate_storage_policy_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ResolutionCandidateStoragePolicy | Unset, data)

        candidate_storage_policy = _parse_candidate_storage_policy(d.pop("candidate_storage_policy", UNSET))

        def _parse_cannot_link_rules(data: object) -> list[ResolutionCannotLinkRule] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                cannot_link_rules_type_0 = []
                _cannot_link_rules_type_0 = data
                for cannot_link_rules_type_0_item_data in _cannot_link_rules_type_0:
                    cannot_link_rules_type_0_item = ResolutionCannotLinkRule.from_dict(
                        cannot_link_rules_type_0_item_data
                    )

                    cannot_link_rules_type_0.append(cannot_link_rules_type_0_item)

                return cannot_link_rules_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[ResolutionCannotLinkRule] | None | Unset, data)

        cannot_link_rules = _parse_cannot_link_rules(d.pop("cannot_link_rules", UNSET))

        def _parse_cluster_validation_policy(
            data: object,
        ) -> EntityResolutionContractUpdateClusterValidationPolicyType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                cluster_validation_policy_type_0 = EntityResolutionContractUpdateClusterValidationPolicyType0.from_dict(
                    data
                )

                return cluster_validation_policy_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityResolutionContractUpdateClusterValidationPolicyType0 | None | Unset, data)

        cluster_validation_policy = _parse_cluster_validation_policy(d.pop("cluster_validation_policy", UNSET))

        def _parse_composite_key_config(data: object) -> None | ResolutionCompositeKeyConfig | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                composite_key_config_type_0 = ResolutionCompositeKeyConfig.from_dict(data)

                return composite_key_config_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ResolutionCompositeKeyConfig | Unset, data)

        composite_key_config = _parse_composite_key_config(d.pop("composite_key_config", UNSET))

        def _parse_enabled(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        enabled = _parse_enabled(d.pop("enabled", UNSET))

        def _parse_hard_identifier_namespaces(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                hard_identifier_namespaces_type_0 = cast(list[str], data)

                return hard_identifier_namespaces_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        hard_identifier_namespaces = _parse_hard_identifier_namespaces(d.pop("hard_identifier_namespaces", UNSET))

        def _parse_identifier_role_config(
            data: object,
        ) -> EntityResolutionContractUpdateIdentifierRoleConfigType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                identifier_role_config_type_0 = EntityResolutionContractUpdateIdentifierRoleConfigType0.from_dict(data)

                return identifier_role_config_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityResolutionContractUpdateIdentifierRoleConfigType0 | None | Unset, data)

        identifier_role_config = _parse_identifier_role_config(d.pop("identifier_role_config", UNSET))

        def _parse_metadata_json(data: object) -> EntityResolutionContractUpdateMetadataJsonType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                metadata_json_type_0 = EntityResolutionContractUpdateMetadataJsonType0.from_dict(data)

                return metadata_json_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityResolutionContractUpdateMetadataJsonType0 | None | Unset, data)

        metadata_json = _parse_metadata_json(d.pop("metadata_json", UNSET))

        def _parse_qa_sample_size(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        qa_sample_size = _parse_qa_sample_size(d.pop("qa_sample_size", UNSET))

        def _parse_resolution_profile(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        resolution_profile = _parse_resolution_profile(d.pop("resolution_profile", UNSET))

        def _parse_review_mode(data: object) -> EntityResolutionContractUpdateReviewModeType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                review_mode_type_0 = EntityResolutionContractUpdateReviewModeType0(data)

                return review_mode_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityResolutionContractUpdateReviewModeType0 | None | Unset, data)

        review_mode = _parse_review_mode(d.pop("review_mode", UNSET))

        def _parse_splink_blocking_config(data: object) -> None | ResolutionBlockingConfig | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                splink_blocking_config_type_0 = ResolutionBlockingConfig.from_dict(data)

                return splink_blocking_config_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ResolutionBlockingConfig | Unset, data)

        splink_blocking_config = _parse_splink_blocking_config(d.pop("splink_blocking_config", UNSET))

        def _parse_splink_comparison_config(
            data: object,
        ) -> EntityResolutionContractUpdateSplinkComparisonConfigType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                splink_comparison_config_type_0 = EntityResolutionContractUpdateSplinkComparisonConfigType0.from_dict(
                    data
                )

                return splink_comparison_config_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityResolutionContractUpdateSplinkComparisonConfigType0 | None | Unset, data)

        splink_comparison_config = _parse_splink_comparison_config(d.pop("splink_comparison_config", UNSET))

        def _parse_strategy(data: object) -> EntityResolutionContractUpdateStrategyType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                strategy_type_0 = EntityResolutionContractUpdateStrategyType0(data)

                return strategy_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityResolutionContractUpdateStrategyType0 | None | Unset, data)

        strategy = _parse_strategy(d.pop("strategy", UNSET))

        def _parse_survivorship_policy(
            data: object,
        ) -> EntityResolutionContractUpdateSurvivorshipPolicyType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                survivorship_policy_type_0 = EntityResolutionContractUpdateSurvivorshipPolicyType0.from_dict(data)

                return survivorship_policy_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(EntityResolutionContractUpdateSurvivorshipPolicyType0 | None | Unset, data)

        survivorship_policy = _parse_survivorship_policy(d.pop("survivorship_policy", UNSET))

        def _parse_weak_identifier_namespaces(data: object) -> list[str] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                weak_identifier_namespaces_type_0 = cast(list[str], data)

                return weak_identifier_namespaces_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[str] | None | Unset, data)

        weak_identifier_namespaces = _parse_weak_identifier_namespaces(d.pop("weak_identifier_namespaces", UNSET))

        entity_resolution_contract_update = cls(
            activation_gate_config=activation_gate_config,
            auto_apply_confidence=auto_apply_confidence,
            candidate_storage_policy=candidate_storage_policy,
            cannot_link_rules=cannot_link_rules,
            cluster_validation_policy=cluster_validation_policy,
            composite_key_config=composite_key_config,
            enabled=enabled,
            hard_identifier_namespaces=hard_identifier_namespaces,
            identifier_role_config=identifier_role_config,
            metadata_json=metadata_json,
            qa_sample_size=qa_sample_size,
            resolution_profile=resolution_profile,
            review_mode=review_mode,
            splink_blocking_config=splink_blocking_config,
            splink_comparison_config=splink_comparison_config,
            strategy=strategy,
            survivorship_policy=survivorship_policy,
            weak_identifier_namespaces=weak_identifier_namespaces,
        )

        entity_resolution_contract_update.additional_properties = d
        return entity_resolution_contract_update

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
