"""Resolution contract, run, and candidate table models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

import sqlalchemy as sa
from sqlalchemy import Boolean, Column, Float, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin
from backend.models.knowledge.identity_resolution_constants import (
    ENTITY_RESOLUTION_ACTIVE_ROOT_UNIQUE_INDEX,
    RESOLUTION_RUN_PENDING,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    REVIEW_MODE_MANUAL,
)


class EntityResolutionContract(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Per-entity-type policy for deterministic IDs, Splink, and survivorship."""

    __tablename__ = "entity_resolution_contracts"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "project_id",
            "project_branch_id",
            "entity_type_name",
            "version",
            name="uq_entity_resolution_contract_version",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_entity_resolution_contracts_scope",
            "tenant_id",
            "project_id",
            "project_branch_id",
            "entity_type_name",
            "enabled",
        ),
    )

    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    entity_type_name: str = Field(max_length=64)
    version: int = Field(default=1, sa_column=Column(Integer, nullable=False))
    enabled: bool = Field(default=True, sa_column=Column(Boolean, nullable=False))
    strategy: str = Field(
        default=RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
        max_length=32,
    )
    hard_identifier_namespaces: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    weak_identifier_namespaces: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    identifier_role_config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    composite_key_config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    splink_blocking_config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    splink_comparison_config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    cannot_link_rules: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    # Approved per-name decisions, the mirror image of cannot_link_rules: each
    # entry declares that every record sharing one canonical name in this type
    # is the same entity, so the group merges deterministically and never
    # reaches the adjudicator.
    #
    # Stored ON THE CONTRACT rather than in a table of its own so it inherits
    # what the contract already has: versioning, branch scope, purge, and the
    # existing edit path. A run pins contract_id, so the rules that produced a
    # run's deterministic merges stay recoverable from the version it recorded
    # -- which a separate, unversioned table could not promise.
    name_rules: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    survivorship_policy: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    candidate_storage_policy: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    qa_sample_size: int = Field(default=200, sa_column=Column(Integer, nullable=False))
    # M3 auto-apply confidence gate: a decisive outcome from the served M3 reranker at
    # or above this confidence auto-applies; below it (and M3's insufficient_context)
    # escalates per-pair to the LLM judge, whose outcome then applies. Default 0.0 =
    # auto-apply every outcome (the chat-LLM judge's verdicts are always applied). This
    # is NOT a match-probability threshold -- the categorical outcome is still the decision.
    auto_apply_confidence: float = Field(
        default=0.0, sa_column=Column(Float, nullable=False, server_default="0.0")
    )
    # Where M3's below-gate uncertain tail goes: "manual" (human review queue) or
    # "llm" (escalate per-pair to the LLM judge). See REVIEW_MODES.
    review_mode: str = Field(
        default=REVIEW_MODE_MANUAL,
        sa_column=Column(Text, nullable=False, server_default=REVIEW_MODE_MANUAL),
    )
    activation_gate_config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    cluster_validation_policy: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    # The Main-scope contract version this row's lineage descends from, or NULL
    # when the type had no Main contract when the lineage started. Stamped by
    # ``supersede_contract`` from the version it supersedes, never accepted from
    # a caller: branch merge promotes a branch's policy onto Main only while
    # Main's active version is still that ancestor, so a Main-side edit made
    # after the branch was cut cannot be reverted by merging the branch.
    main_base_version: Optional[int] = Field(default=None, sa_column=Column(Integer, nullable=True))
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    updated_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )


class EntityResolutionRun(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One contract-backed batch entity-resolution run."""

    __tablename__ = "entity_resolution_runs"
    __table_args__ = (
        Index(
            "ix_entity_resolution_runs_project_status",
            "tenant_id",
            "project_id",
            "project_branch_id",
            "status",
        ),
        Index("ix_entity_resolution_runs_contract", "contract_id"),
        Index(
            ENTITY_RESOLUTION_ACTIVE_ROOT_UNIQUE_INDEX,
            "project_id",
            "contract_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=sa.text(
                "status IN ('queued', 'running', 'cancelling') "
                "AND engine <> 'graph_repair' "
                "AND (metadata_json #>> '{resolution_cycle,cycle_run_id}') IS NULL"
            ),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    contract_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_resolution_contracts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    contract_version: int = Field(sa_column=Column(Integer, nullable=False))
    entity_type_name: str = Field(max_length=64)
    status: str = Field(default=RESOLUTION_RUN_PENDING, max_length=32)
    engine: str = Field(default="splink_duckdb", max_length=64)
    started_at: Optional[datetime] = Field(default=None)
    completed_at: Optional[datetime] = Field(default=None)
    counts: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    # Live stage progress written mid-run by the resolution worker in short,
    # separately committed transactions: {"stage", "stage_index", "stage_total",
    # "detail": {...counts...}, "updated_at"}. Empty until the run executes.
    progress: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    error_text: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class EntityResolutionCandidate(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """An adjudicated candidate pair under one contract.

    Emitted by the deterministic hard-identifier path or a categorical adjudicator
    (M3 reranker / LLM judge). ``score`` holds the adjudicator's self-reported
    confidence in the outcome (recorded in ``evidence``); it is audit metadata and
    never a threshold -- the categorical outcome is the decision.
    """

    __tablename__ = "entity_resolution_candidates"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "pair_key",
            "source_kind",
            "project_branch_id",
            name="uq_entity_resolution_candidates_run_pair_source",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_entity_resolution_candidates_run_action", "run_id", "action"),
        Index(
            "ix_entity_resolution_candidates_project_pair",
            "tenant_id",
            "project_id",
            "pair_key",
        ),
        Index("ix_entity_resolution_candidates_decision", "decision_id"),
        Index("ix_entity_resolution_candidates_source_entity", "source_entity_id"),
        Index(
            "ix_entity_resolution_candidates_candidate_entity",
            "candidate_entity_id",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_resolution_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    contract_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_resolution_contracts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    )
    contract_version: int = Field(sa_column=Column(Integer, nullable=False))
    entity_type_name: str = Field(max_length=64)
    pair_key: str = Field(max_length=160)
    source_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
    candidate_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
    source_kind: str = Field(max_length=64)
    score: float = Field(default=0.0, sa_column=Column(Float, nullable=False))
    action: str = Field(max_length=32)
    explanation: str = Field(default="", sa_column=Column(Text, nullable=False))
    evidence: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    decision_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_resolution_decisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
