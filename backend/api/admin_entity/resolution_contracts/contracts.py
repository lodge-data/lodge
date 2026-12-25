"""Request and response models for entity-resolution contract admin routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from backend.api.admin_entity.resolution_contracts.config_models import (
    ResolutionActivationGateConfig,
    ResolutionBlockingConfig,
    ResolutionCandidateStoragePolicy,
    ResolutionCannotLinkRule,
    ResolutionCompositeKeyConfig,
)
from backend.modules.ontology.identity_resolution import (
    DEFAULT_CANDIDATE_STORAGE_POLICY,
    DEFAULT_CLUSTER_VALIDATION_POLICY,
)

ResolutionStrategy = Literal["disabled", "deterministic_only", "probabilistic_auto", "qa_sample"]

_STRATEGY_DESCRIPTION = (
    "disabled finds nothing; deterministic_only merges on hard identifiers, "
    "entity-unique composite keys, and approved name rules; probabilistic_auto also "
    "blocks candidate pairs and needs an adjudicator (served M3 or a configured chat "
    "agent for the LLM judge). Contracts Lodge creates implicitly, when a run names "
    "only entity_type_name or after materialization, are disabled unless the type has "
    "a built-in hard identifier namespace."
)
_COMPOSITE_KEY_DESCRIPTION = (
    "Deterministic identity keys: entities whose values agree on every component of a "
    "key merge. Use scope project for values every source shares (email, national ID, "
    "name plus birth date), so the same entity matches across source tables; use "
    "source_asset for row IDs that only mean something inside one table. The scope "
    "defaults to project unless a component is per-source. See docs "
    "entity-resolution-runtime.md, Composite keys."
)
_SPLINK_COMPARISON_DESCRIPTION = "Stored with the contract; current adjudicators do not read it."


class EntityResolutionContractCreate(BaseModel):
    project_id: uuid.UUID
    entity_type_name: str = Field(max_length=64)
    strategy: ResolutionStrategy = Field(
        default="probabilistic_auto", description=_STRATEGY_DESCRIPTION
    )
    resolution_profile: Optional[str] = Field(default=None, max_length=64)
    hard_identifier_namespaces: list[str] = Field(default_factory=list)
    weak_identifier_namespaces: list[str] = Field(default_factory=list)
    identifier_role_config: dict[str, Any] = Field(default_factory=dict)
    composite_key_config: ResolutionCompositeKeyConfig = Field(
        default_factory=ResolutionCompositeKeyConfig, description=_COMPOSITE_KEY_DESCRIPTION
    )
    splink_blocking_config: ResolutionBlockingConfig = Field(
        default_factory=ResolutionBlockingConfig
    )
    splink_comparison_config: dict[str, Any] = Field(
        default_factory=dict, description=_SPLINK_COMPARISON_DESCRIPTION
    )
    cannot_link_rules: list[ResolutionCannotLinkRule] = Field(default_factory=list)
    survivorship_policy: dict[str, Any] = Field(default_factory=dict)
    candidate_storage_policy: ResolutionCandidateStoragePolicy = Field(
        default_factory=lambda: ResolutionCandidateStoragePolicy(**DEFAULT_CANDIDATE_STORAGE_POLICY)
    )
    qa_sample_size: int = Field(default=200, ge=0, le=10_000)
    auto_apply_confidence: float = Field(default=0.0, ge=0, le=1)
    review_mode: Literal["manual", "llm"] = Field(default="manual")
    activation_gate_config: ResolutionActivationGateConfig = Field(
        default_factory=ResolutionActivationGateConfig
    )
    cluster_validation_policy: dict[str, Any] = Field(
        default_factory=lambda: dict(DEFAULT_CLUSTER_VALIDATION_POLICY)
    )
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class EntityResolutionContractUpdate(BaseModel):
    strategy: Optional[ResolutionStrategy] = Field(default=None, description=_STRATEGY_DESCRIPTION)
    resolution_profile: Optional[str] = Field(default=None, max_length=64)
    hard_identifier_namespaces: Optional[list[str]] = None
    weak_identifier_namespaces: Optional[list[str]] = None
    identifier_role_config: Optional[dict[str, Any]] = None
    composite_key_config: Optional[ResolutionCompositeKeyConfig] = Field(
        default=None,
        description=_COMPOSITE_KEY_DESCRIPTION + " Replaces the stored config when set.",
    )
    splink_blocking_config: Optional[ResolutionBlockingConfig] = Field(
        default=None, description="Replaces the stored blocking config when set."
    )
    splink_comparison_config: Optional[dict[str, Any]] = Field(
        default=None, description=_SPLINK_COMPARISON_DESCRIPTION
    )
    cannot_link_rules: Optional[list[ResolutionCannotLinkRule]] = None
    survivorship_policy: Optional[dict[str, Any]] = None
    candidate_storage_policy: Optional[ResolutionCandidateStoragePolicy] = None
    qa_sample_size: Optional[int] = Field(default=None, ge=0, le=10_000)
    auto_apply_confidence: Optional[float] = Field(default=None, ge=0, le=1)
    review_mode: Optional[Literal["manual", "llm"]] = Field(default=None)
    activation_gate_config: Optional[ResolutionActivationGateConfig] = None
    cluster_validation_policy: Optional[dict[str, Any]] = None
    metadata_json: Optional[dict[str, Any]] = None
    enabled: Optional[bool] = None


class EntityResolutionContractRead(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    entity_type_name: str
    version: int
    enabled: bool
    strategy: str
    resolution_profile: str
    resolution_profile_manifest: dict[str, Any]
    hard_identifier_namespaces: list[str]
    weak_identifier_namespaces: list[str]
    identifier_role_config: dict[str, Any]
    composite_key_config: dict[str, Any]
    splink_blocking_config: dict[str, Any]
    splink_comparison_config: dict[str, Any]
    cannot_link_rules: list[dict[str, Any]]
    survivorship_policy: dict[str, Any]
    candidate_storage_policy: dict[str, Any]
    qa_sample_size: int
    auto_apply_confidence: float
    review_mode: str
    activation_gate_config: dict[str, Any]
    cluster_validation_policy: dict[str, Any]
    metadata_json: dict[str, Any]
    created_by: Optional[uuid.UUID]
    updated_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


class ResolutionScoringModelRead(BaseModel):
    id: uuid.UUID
    display_name: str
    render_version: int
    served_model_id: str
    model_version_id: uuid.UUID
    deployment_id: uuid.UUID
    model_card_id: uuid.UUID
    is_default: bool = False
    status: Literal["ready"] = "ready"


class ResolutionScoringOptionsRead(BaseModel):
    formula_available: bool = True
    identifier_namespaces: list[str] = Field(default_factory=list)
    configured_models: list[ResolutionScoringModelRead] = Field(default_factory=list)
    configured_model_status: Literal["ready", "not_configured", "unavailable"]
