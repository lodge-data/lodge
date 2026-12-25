from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.entity_resolution_contract_create_review_mode import EntityResolutionContractCreateReviewMode
from ..models.entity_resolution_contract_create_strategy import EntityResolutionContractCreateStrategy
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.entity_resolution_contract_create_cluster_validation_policy import (
        EntityResolutionContractCreateClusterValidationPolicy,
    )
    from ..models.entity_resolution_contract_create_identifier_role_config import (
        EntityResolutionContractCreateIdentifierRoleConfig,
    )
    from ..models.entity_resolution_contract_create_metadata_json import EntityResolutionContractCreateMetadataJson
    from ..models.entity_resolution_contract_create_splink_comparison_config import (
        EntityResolutionContractCreateSplinkComparisonConfig,
    )
    from ..models.entity_resolution_contract_create_survivorship_policy import (
        EntityResolutionContractCreateSurvivorshipPolicy,
    )
    from ..models.resolution_activation_gate_config import ResolutionActivationGateConfig
    from ..models.resolution_blocking_config import ResolutionBlockingConfig
    from ..models.resolution_candidate_storage_policy import ResolutionCandidateStoragePolicy
    from ..models.resolution_cannot_link_rule import ResolutionCannotLinkRule
    from ..models.resolution_composite_key_config import ResolutionCompositeKeyConfig


T = TypeVar("T", bound="EntityResolutionContractCreate")


@_attrs_define
class EntityResolutionContractCreate:
    """
    Attributes:
        entity_type_name (str):
        project_id (UUID):
        activation_gate_config (ResolutionActivationGateConfig | Unset): Checks that must pass before a run's merges are
            activated.
        auto_apply_confidence (float | Unset):  Default: 0.0.
        candidate_storage_policy (ResolutionCandidateStoragePolicy | Unset): Which candidate rows a run persists for
            later reads.
        cannot_link_rules (list[ResolutionCannotLinkRule] | Unset):
        cluster_validation_policy (EntityResolutionContractCreateClusterValidationPolicy | Unset):
        composite_key_config (ResolutionCompositeKeyConfig | Unset): Composite identity keys for the entity type.
        hard_identifier_namespaces (list[str] | Unset):
        identifier_role_config (EntityResolutionContractCreateIdentifierRoleConfig | Unset):
        metadata_json (EntityResolutionContractCreateMetadataJson | Unset):
        qa_sample_size (int | Unset):  Default: 200.
        resolution_profile (None | str | Unset):
        review_mode (EntityResolutionContractCreateReviewMode | Unset):  Default:
            EntityResolutionContractCreateReviewMode.MANUAL.
        splink_blocking_config (ResolutionBlockingConfig | Unset): How candidate pairs are generated before they are
            adjudicated.
        splink_comparison_config (EntityResolutionContractCreateSplinkComparisonConfig | Unset): Stored with the
            contract; current adjudicators do not read it.
        strategy (EntityResolutionContractCreateStrategy | Unset): disabled finds nothing; deterministic_only merges on
            hard identifiers, entity-unique composite keys, and approved name rules; probabilistic_auto also blocks
            candidate pairs and needs an adjudicator (served M3 or a configured chat agent for the LLM judge). Contracts
            Lodge creates implicitly, when a run names only entity_type_name or after materialization, are disabled unless
            the type has a built-in hard identifier namespace. Default:
            EntityResolutionContractCreateStrategy.PROBABILISTIC_AUTO.
        survivorship_policy (EntityResolutionContractCreateSurvivorshipPolicy | Unset):
        weak_identifier_namespaces (list[str] | Unset):
    """

    entity_type_name: str
    project_id: UUID
    activation_gate_config: ResolutionActivationGateConfig | Unset = UNSET
    auto_apply_confidence: float | Unset = 0.0
    candidate_storage_policy: ResolutionCandidateStoragePolicy | Unset = UNSET
    cannot_link_rules: list[ResolutionCannotLinkRule] | Unset = UNSET
    cluster_validation_policy: EntityResolutionContractCreateClusterValidationPolicy | Unset = UNSET
    composite_key_config: ResolutionCompositeKeyConfig | Unset = UNSET
    hard_identifier_namespaces: list[str] | Unset = UNSET
    identifier_role_config: EntityResolutionContractCreateIdentifierRoleConfig | Unset = UNSET
    metadata_json: EntityResolutionContractCreateMetadataJson | Unset = UNSET
    qa_sample_size: int | Unset = 200
    resolution_profile: None | str | Unset = UNSET
    review_mode: EntityResolutionContractCreateReviewMode | Unset = EntityResolutionContractCreateReviewMode.MANUAL
    splink_blocking_config: ResolutionBlockingConfig | Unset = UNSET
    splink_comparison_config: EntityResolutionContractCreateSplinkComparisonConfig | Unset = UNSET
    strategy: EntityResolutionContractCreateStrategy | Unset = EntityResolutionContractCreateStrategy.PROBABILISTIC_AUTO
    survivorship_policy: EntityResolutionContractCreateSurvivorshipPolicy | Unset = UNSET
    weak_identifier_namespaces: list[str] | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        entity_type_name = self.entity_type_name

        project_id = str(self.project_id)

        activation_gate_config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.activation_gate_config, Unset):
            activation_gate_config = self.activation_gate_config.to_dict()

        auto_apply_confidence = self.auto_apply_confidence

        candidate_storage_policy: dict[str, Any] | Unset = UNSET
        if not isinstance(self.candidate_storage_policy, Unset):
            candidate_storage_policy = self.candidate_storage_policy.to_dict()

        cannot_link_rules: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.cannot_link_rules, Unset):
            cannot_link_rules = []
            for cannot_link_rules_item_data in self.cannot_link_rules:
                cannot_link_rules_item = cannot_link_rules_item_data.to_dict()
                cannot_link_rules.append(cannot_link_rules_item)

        cluster_validation_policy: dict[str, Any] | Unset = UNSET
        if not isinstance(self.cluster_validation_policy, Unset):
            cluster_validation_policy = self.cluster_validation_policy.to_dict()

        composite_key_config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.composite_key_config, Unset):
            composite_key_config = self.composite_key_config.to_dict()

        hard_identifier_namespaces: list[str] | Unset = UNSET
        if not isinstance(self.hard_identifier_namespaces, Unset):
            hard_identifier_namespaces = self.hard_identifier_namespaces

        identifier_role_config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.identifier_role_config, Unset):
            identifier_role_config = self.identifier_role_config.to_dict()

        metadata_json: dict[str, Any] | Unset = UNSET
        if not isinstance(self.metadata_json, Unset):
            metadata_json = self.metadata_json.to_dict()

        qa_sample_size = self.qa_sample_size

        resolution_profile: None | str | Unset
        if isinstance(self.resolution_profile, Unset):
            resolution_profile = UNSET
        else:
            resolution_profile = self.resolution_profile

        review_mode: str | Unset = UNSET
        if not isinstance(self.review_mode, Unset):
            review_mode = self.review_mode.value

        splink_blocking_config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.splink_blocking_config, Unset):
            splink_blocking_config = self.splink_blocking_config.to_dict()

        splink_comparison_config: dict[str, Any] | Unset = UNSET
        if not isinstance(self.splink_comparison_config, Unset):
            splink_comparison_config = self.splink_comparison_config.to_dict()

        strategy: str | Unset = UNSET
        if not isinstance(self.strategy, Unset):
            strategy = self.strategy.value

        survivorship_policy: dict[str, Any] | Unset = UNSET
        if not isinstance(self.survivorship_policy, Unset):
            survivorship_policy = self.survivorship_policy.to_dict()

        weak_identifier_namespaces: list[str] | Unset = UNSET
        if not isinstance(self.weak_identifier_namespaces, Unset):
            weak_identifier_namespaces = self.weak_identifier_namespaces

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "entity_type_name": entity_type_name,
                "project_id": project_id,
            }
        )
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
        from ..models.entity_resolution_contract_create_cluster_validation_policy import (
            EntityResolutionContractCreateClusterValidationPolicy,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_create_identifier_role_config import (
            EntityResolutionContractCreateIdentifierRoleConfig,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_create_metadata_json import EntityResolutionContractCreateMetadataJson  # noqa: PLC0415
        from ..models.entity_resolution_contract_create_splink_comparison_config import (
            EntityResolutionContractCreateSplinkComparisonConfig,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_create_survivorship_policy import (
            EntityResolutionContractCreateSurvivorshipPolicy,  # noqa: PLC0415
        )
        from ..models.resolution_activation_gate_config import ResolutionActivationGateConfig  # noqa: PLC0415
        from ..models.resolution_blocking_config import ResolutionBlockingConfig  # noqa: PLC0415
        from ..models.resolution_candidate_storage_policy import ResolutionCandidateStoragePolicy  # noqa: PLC0415
        from ..models.resolution_cannot_link_rule import ResolutionCannotLinkRule  # noqa: PLC0415
        from ..models.resolution_composite_key_config import ResolutionCompositeKeyConfig  # noqa: PLC0415

        d = dict(src_dict)
        entity_type_name = d.pop("entity_type_name")

        project_id = UUID(d.pop("project_id"))

        _activation_gate_config = d.pop("activation_gate_config", UNSET)
        activation_gate_config: ResolutionActivationGateConfig | Unset
        if isinstance(_activation_gate_config, Unset):
            activation_gate_config = UNSET
        else:
            activation_gate_config = ResolutionActivationGateConfig.from_dict(_activation_gate_config)

        auto_apply_confidence = d.pop("auto_apply_confidence", UNSET)

        _candidate_storage_policy = d.pop("candidate_storage_policy", UNSET)
        candidate_storage_policy: ResolutionCandidateStoragePolicy | Unset
        if isinstance(_candidate_storage_policy, Unset):
            candidate_storage_policy = UNSET
        else:
            candidate_storage_policy = ResolutionCandidateStoragePolicy.from_dict(_candidate_storage_policy)

        _cannot_link_rules = d.pop("cannot_link_rules", UNSET)
        cannot_link_rules: list[ResolutionCannotLinkRule] | Unset = UNSET
        if _cannot_link_rules is not UNSET:
            cannot_link_rules = []
            for cannot_link_rules_item_data in _cannot_link_rules:
                cannot_link_rules_item = ResolutionCannotLinkRule.from_dict(cannot_link_rules_item_data)

                cannot_link_rules.append(cannot_link_rules_item)

        _cluster_validation_policy = d.pop("cluster_validation_policy", UNSET)
        cluster_validation_policy: EntityResolutionContractCreateClusterValidationPolicy | Unset
        if isinstance(_cluster_validation_policy, Unset):
            cluster_validation_policy = UNSET
        else:
            cluster_validation_policy = EntityResolutionContractCreateClusterValidationPolicy.from_dict(
                _cluster_validation_policy
            )

        _composite_key_config = d.pop("composite_key_config", UNSET)
        composite_key_config: ResolutionCompositeKeyConfig | Unset
        if isinstance(_composite_key_config, Unset):
            composite_key_config = UNSET
        else:
            composite_key_config = ResolutionCompositeKeyConfig.from_dict(_composite_key_config)

        hard_identifier_namespaces = cast(list[str], d.pop("hard_identifier_namespaces", UNSET))

        _identifier_role_config = d.pop("identifier_role_config", UNSET)
        identifier_role_config: EntityResolutionContractCreateIdentifierRoleConfig | Unset
        if isinstance(_identifier_role_config, Unset):
            identifier_role_config = UNSET
        else:
            identifier_role_config = EntityResolutionContractCreateIdentifierRoleConfig.from_dict(
                _identifier_role_config
            )

        _metadata_json = d.pop("metadata_json", UNSET)
        metadata_json: EntityResolutionContractCreateMetadataJson | Unset
        if isinstance(_metadata_json, Unset):
            metadata_json = UNSET
        else:
            metadata_json = EntityResolutionContractCreateMetadataJson.from_dict(_metadata_json)

        qa_sample_size = d.pop("qa_sample_size", UNSET)

        def _parse_resolution_profile(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        resolution_profile = _parse_resolution_profile(d.pop("resolution_profile", UNSET))

        _review_mode = d.pop("review_mode", UNSET)
        review_mode: EntityResolutionContractCreateReviewMode | Unset
        if isinstance(_review_mode, Unset):
            review_mode = UNSET
        else:
            review_mode = EntityResolutionContractCreateReviewMode(_review_mode)

        _splink_blocking_config = d.pop("splink_blocking_config", UNSET)
        splink_blocking_config: ResolutionBlockingConfig | Unset
        if isinstance(_splink_blocking_config, Unset):
            splink_blocking_config = UNSET
        else:
            splink_blocking_config = ResolutionBlockingConfig.from_dict(_splink_blocking_config)

        _splink_comparison_config = d.pop("splink_comparison_config", UNSET)
        splink_comparison_config: EntityResolutionContractCreateSplinkComparisonConfig | Unset
        if isinstance(_splink_comparison_config, Unset):
            splink_comparison_config = UNSET
        else:
            splink_comparison_config = EntityResolutionContractCreateSplinkComparisonConfig.from_dict(
                _splink_comparison_config
            )

        _strategy = d.pop("strategy", UNSET)
        strategy: EntityResolutionContractCreateStrategy | Unset
        if isinstance(_strategy, Unset):
            strategy = UNSET
        else:
            strategy = EntityResolutionContractCreateStrategy(_strategy)

        _survivorship_policy = d.pop("survivorship_policy", UNSET)
        survivorship_policy: EntityResolutionContractCreateSurvivorshipPolicy | Unset
        if isinstance(_survivorship_policy, Unset):
            survivorship_policy = UNSET
        else:
            survivorship_policy = EntityResolutionContractCreateSurvivorshipPolicy.from_dict(_survivorship_policy)

        weak_identifier_namespaces = cast(list[str], d.pop("weak_identifier_namespaces", UNSET))

        entity_resolution_contract_create = cls(
            entity_type_name=entity_type_name,
            project_id=project_id,
            activation_gate_config=activation_gate_config,
            auto_apply_confidence=auto_apply_confidence,
            candidate_storage_policy=candidate_storage_policy,
            cannot_link_rules=cannot_link_rules,
            cluster_validation_policy=cluster_validation_policy,
            composite_key_config=composite_key_config,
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

        entity_resolution_contract_create.additional_properties = d
        return entity_resolution_contract_create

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
