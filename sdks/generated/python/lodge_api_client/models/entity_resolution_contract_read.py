from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

if TYPE_CHECKING:
    from ..models.entity_resolution_contract_read_activation_gate_config import (
        EntityResolutionContractReadActivationGateConfig,
    )
    from ..models.entity_resolution_contract_read_candidate_storage_policy import (
        EntityResolutionContractReadCandidateStoragePolicy,
    )
    from ..models.entity_resolution_contract_read_cannot_link_rules_item import (
        EntityResolutionContractReadCannotLinkRulesItem,
    )
    from ..models.entity_resolution_contract_read_cluster_validation_policy import (
        EntityResolutionContractReadClusterValidationPolicy,
    )
    from ..models.entity_resolution_contract_read_composite_key_config import (
        EntityResolutionContractReadCompositeKeyConfig,
    )
    from ..models.entity_resolution_contract_read_identifier_role_config import (
        EntityResolutionContractReadIdentifierRoleConfig,
    )
    from ..models.entity_resolution_contract_read_metadata_json import EntityResolutionContractReadMetadataJson
    from ..models.entity_resolution_contract_read_resolution_profile_manifest import (
        EntityResolutionContractReadResolutionProfileManifest,
    )
    from ..models.entity_resolution_contract_read_splink_blocking_config import (
        EntityResolutionContractReadSplinkBlockingConfig,
    )
    from ..models.entity_resolution_contract_read_splink_comparison_config import (
        EntityResolutionContractReadSplinkComparisonConfig,
    )
    from ..models.entity_resolution_contract_read_survivorship_policy import (
        EntityResolutionContractReadSurvivorshipPolicy,
    )


T = TypeVar("T", bound="EntityResolutionContractRead")


@_attrs_define
class EntityResolutionContractRead:
    """
    Attributes:
        activation_gate_config (EntityResolutionContractReadActivationGateConfig):
        auto_apply_confidence (float):
        candidate_storage_policy (EntityResolutionContractReadCandidateStoragePolicy):
        cannot_link_rules (list[EntityResolutionContractReadCannotLinkRulesItem]):
        cluster_validation_policy (EntityResolutionContractReadClusterValidationPolicy):
        composite_key_config (EntityResolutionContractReadCompositeKeyConfig):
        created_at (datetime.datetime):
        created_by (None | UUID):
        enabled (bool):
        entity_type_name (str):
        hard_identifier_namespaces (list[str]):
        id (UUID):
        identifier_role_config (EntityResolutionContractReadIdentifierRoleConfig):
        metadata_json (EntityResolutionContractReadMetadataJson):
        project_id (UUID):
        qa_sample_size (int):
        resolution_profile (str):
        resolution_profile_manifest (EntityResolutionContractReadResolutionProfileManifest):
        review_mode (str):
        splink_blocking_config (EntityResolutionContractReadSplinkBlockingConfig):
        splink_comparison_config (EntityResolutionContractReadSplinkComparisonConfig):
        strategy (str):
        survivorship_policy (EntityResolutionContractReadSurvivorshipPolicy):
        tenant_id (None | UUID):
        updated_at (datetime.datetime):
        updated_by (None | UUID):
        version (int):
        weak_identifier_namespaces (list[str]):
    """

    activation_gate_config: EntityResolutionContractReadActivationGateConfig
    auto_apply_confidence: float
    candidate_storage_policy: EntityResolutionContractReadCandidateStoragePolicy
    cannot_link_rules: list[EntityResolutionContractReadCannotLinkRulesItem]
    cluster_validation_policy: EntityResolutionContractReadClusterValidationPolicy
    composite_key_config: EntityResolutionContractReadCompositeKeyConfig
    created_at: datetime.datetime
    created_by: None | UUID
    enabled: bool
    entity_type_name: str
    hard_identifier_namespaces: list[str]
    id: UUID
    identifier_role_config: EntityResolutionContractReadIdentifierRoleConfig
    metadata_json: EntityResolutionContractReadMetadataJson
    project_id: UUID
    qa_sample_size: int
    resolution_profile: str
    resolution_profile_manifest: EntityResolutionContractReadResolutionProfileManifest
    review_mode: str
    splink_blocking_config: EntityResolutionContractReadSplinkBlockingConfig
    splink_comparison_config: EntityResolutionContractReadSplinkComparisonConfig
    strategy: str
    survivorship_policy: EntityResolutionContractReadSurvivorshipPolicy
    tenant_id: None | UUID
    updated_at: datetime.datetime
    updated_by: None | UUID
    version: int
    weak_identifier_namespaces: list[str]
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        activation_gate_config = self.activation_gate_config.to_dict()

        auto_apply_confidence = self.auto_apply_confidence

        candidate_storage_policy = self.candidate_storage_policy.to_dict()

        cannot_link_rules = []
        for cannot_link_rules_item_data in self.cannot_link_rules:
            cannot_link_rules_item = cannot_link_rules_item_data.to_dict()
            cannot_link_rules.append(cannot_link_rules_item)

        cluster_validation_policy = self.cluster_validation_policy.to_dict()

        composite_key_config = self.composite_key_config.to_dict()

        created_at = self.created_at.isoformat()

        created_by: None | str
        if isinstance(self.created_by, UUID):
            created_by = str(self.created_by)
        else:
            created_by = self.created_by

        enabled = self.enabled

        entity_type_name = self.entity_type_name

        hard_identifier_namespaces = self.hard_identifier_namespaces

        id = str(self.id)

        identifier_role_config = self.identifier_role_config.to_dict()

        metadata_json = self.metadata_json.to_dict()

        project_id = str(self.project_id)

        qa_sample_size = self.qa_sample_size

        resolution_profile = self.resolution_profile

        resolution_profile_manifest = self.resolution_profile_manifest.to_dict()

        review_mode = self.review_mode

        splink_blocking_config = self.splink_blocking_config.to_dict()

        splink_comparison_config = self.splink_comparison_config.to_dict()

        strategy = self.strategy

        survivorship_policy = self.survivorship_policy.to_dict()

        tenant_id: None | str
        if isinstance(self.tenant_id, UUID):
            tenant_id = str(self.tenant_id)
        else:
            tenant_id = self.tenant_id

        updated_at = self.updated_at.isoformat()

        updated_by: None | str
        if isinstance(self.updated_by, UUID):
            updated_by = str(self.updated_by)
        else:
            updated_by = self.updated_by

        version = self.version

        weak_identifier_namespaces = self.weak_identifier_namespaces

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "activation_gate_config": activation_gate_config,
                "auto_apply_confidence": auto_apply_confidence,
                "candidate_storage_policy": candidate_storage_policy,
                "cannot_link_rules": cannot_link_rules,
                "cluster_validation_policy": cluster_validation_policy,
                "composite_key_config": composite_key_config,
                "created_at": created_at,
                "created_by": created_by,
                "enabled": enabled,
                "entity_type_name": entity_type_name,
                "hard_identifier_namespaces": hard_identifier_namespaces,
                "id": id,
                "identifier_role_config": identifier_role_config,
                "metadata_json": metadata_json,
                "project_id": project_id,
                "qa_sample_size": qa_sample_size,
                "resolution_profile": resolution_profile,
                "resolution_profile_manifest": resolution_profile_manifest,
                "review_mode": review_mode,
                "splink_blocking_config": splink_blocking_config,
                "splink_comparison_config": splink_comparison_config,
                "strategy": strategy,
                "survivorship_policy": survivorship_policy,
                "tenant_id": tenant_id,
                "updated_at": updated_at,
                "updated_by": updated_by,
                "version": version,
                "weak_identifier_namespaces": weak_identifier_namespaces,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.entity_resolution_contract_read_activation_gate_config import (
            EntityResolutionContractReadActivationGateConfig,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_read_candidate_storage_policy import (
            EntityResolutionContractReadCandidateStoragePolicy,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_read_cannot_link_rules_item import (
            EntityResolutionContractReadCannotLinkRulesItem,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_read_cluster_validation_policy import (
            EntityResolutionContractReadClusterValidationPolicy,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_read_composite_key_config import (
            EntityResolutionContractReadCompositeKeyConfig,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_read_identifier_role_config import (
            EntityResolutionContractReadIdentifierRoleConfig,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_read_metadata_json import EntityResolutionContractReadMetadataJson  # noqa: PLC0415
        from ..models.entity_resolution_contract_read_resolution_profile_manifest import (
            EntityResolutionContractReadResolutionProfileManifest,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_read_splink_blocking_config import (
            EntityResolutionContractReadSplinkBlockingConfig,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_read_splink_comparison_config import (
            EntityResolutionContractReadSplinkComparisonConfig,  # noqa: PLC0415
        )
        from ..models.entity_resolution_contract_read_survivorship_policy import (
            EntityResolutionContractReadSurvivorshipPolicy,  # noqa: PLC0415
        )

        d = dict(src_dict)
        activation_gate_config = EntityResolutionContractReadActivationGateConfig.from_dict(
            d.pop("activation_gate_config")
        )

        auto_apply_confidence = d.pop("auto_apply_confidence")

        candidate_storage_policy = EntityResolutionContractReadCandidateStoragePolicy.from_dict(
            d.pop("candidate_storage_policy")
        )

        cannot_link_rules = []
        _cannot_link_rules = d.pop("cannot_link_rules")
        for cannot_link_rules_item_data in _cannot_link_rules:
            cannot_link_rules_item = EntityResolutionContractReadCannotLinkRulesItem.from_dict(
                cannot_link_rules_item_data
            )

            cannot_link_rules.append(cannot_link_rules_item)

        cluster_validation_policy = EntityResolutionContractReadClusterValidationPolicy.from_dict(
            d.pop("cluster_validation_policy")
        )

        composite_key_config = EntityResolutionContractReadCompositeKeyConfig.from_dict(d.pop("composite_key_config"))

        created_at = datetime.datetime.fromisoformat(d.pop("created_at"))

        def _parse_created_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_by_type_0 = UUID(data)

                return created_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        created_by = _parse_created_by(d.pop("created_by"))

        enabled = d.pop("enabled")

        entity_type_name = d.pop("entity_type_name")

        hard_identifier_namespaces = cast(list[str], d.pop("hard_identifier_namespaces"))

        id = UUID(d.pop("id"))

        identifier_role_config = EntityResolutionContractReadIdentifierRoleConfig.from_dict(
            d.pop("identifier_role_config")
        )

        metadata_json = EntityResolutionContractReadMetadataJson.from_dict(d.pop("metadata_json"))

        project_id = UUID(d.pop("project_id"))

        qa_sample_size = d.pop("qa_sample_size")

        resolution_profile = d.pop("resolution_profile")

        resolution_profile_manifest = EntityResolutionContractReadResolutionProfileManifest.from_dict(
            d.pop("resolution_profile_manifest")
        )

        review_mode = d.pop("review_mode")

        splink_blocking_config = EntityResolutionContractReadSplinkBlockingConfig.from_dict(
            d.pop("splink_blocking_config")
        )

        splink_comparison_config = EntityResolutionContractReadSplinkComparisonConfig.from_dict(
            d.pop("splink_comparison_config")
        )

        strategy = d.pop("strategy")

        survivorship_policy = EntityResolutionContractReadSurvivorshipPolicy.from_dict(d.pop("survivorship_policy"))

        def _parse_tenant_id(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                tenant_id_type_0 = UUID(data)

                return tenant_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        tenant_id = _parse_tenant_id(d.pop("tenant_id"))

        updated_at = datetime.datetime.fromisoformat(d.pop("updated_at"))

        def _parse_updated_by(data: object) -> None | UUID:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                updated_by_type_0 = UUID(data)

                return updated_by_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | UUID, data)

        updated_by = _parse_updated_by(d.pop("updated_by"))

        version = d.pop("version")

        weak_identifier_namespaces = cast(list[str], d.pop("weak_identifier_namespaces"))

        entity_resolution_contract_read = cls(
            activation_gate_config=activation_gate_config,
            auto_apply_confidence=auto_apply_confidence,
            candidate_storage_policy=candidate_storage_policy,
            cannot_link_rules=cannot_link_rules,
            cluster_validation_policy=cluster_validation_policy,
            composite_key_config=composite_key_config,
            created_at=created_at,
            created_by=created_by,
            enabled=enabled,
            entity_type_name=entity_type_name,
            hard_identifier_namespaces=hard_identifier_namespaces,
            id=id,
            identifier_role_config=identifier_role_config,
            metadata_json=metadata_json,
            project_id=project_id,
            qa_sample_size=qa_sample_size,
            resolution_profile=resolution_profile,
            resolution_profile_manifest=resolution_profile_manifest,
            review_mode=review_mode,
            splink_blocking_config=splink_blocking_config,
            splink_comparison_config=splink_comparison_config,
            strategy=strategy,
            survivorship_policy=survivorship_policy,
            tenant_id=tenant_id,
            updated_at=updated_at,
            updated_by=updated_by,
            version=version,
            weak_identifier_namespaces=weak_identifier_namespaces,
        )

        entity_resolution_contract_read.additional_properties = d
        return entity_resolution_contract_read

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
