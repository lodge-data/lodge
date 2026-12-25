"""Operating graph action types, runs, state, and audit events."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.auth.api_key_origin import register_api_key_origin
from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin
from backend.models.knowledge.ontology_operation_vocabulary import (
    IDEMPOTENCY_KEY_MAX_LENGTH,
    OPEN_RUN_STATUSES,
    OPERATION_ADAPTERS,
    OPERATION_EVENT_KINDS,
    OPERATION_RUN_STATUSES,
    OPERATION_TYPE_STATUSES,
    REVIEW_PENDING_RUN_STATUSES,
    WORKER_BACKED_OPERATION_ADAPTERS,
)


class OntologyOperationTypeDefinition(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Project-scoped action type for governed ontology object changes."""

    __tablename__ = "ontology_operation_type_definitions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active','archived')",
            name="ck_ontology_operation_type_status",
        ),
        CheckConstraint(
            "execution_adapter IN ('noop','notification','webhook','email','connector_write',"
            "'function','agent_task','model_inference','media_comparison',"
            "'observation_identity_correction',"
            "'resource_task','route_planning')",
            name="ck_ontology_operation_type_adapter",
        ),
        Index(
            "uq_ontology_operation_type_project_name_active",
            "tenant_id",
            "project_id",
            "project_branch_id",
            "name",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "ix_ontology_operation_type_project_target",
            "tenant_id",
            "project_id",
            "target_entity_type",
            "status",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    name: str = Field(max_length=64)
    display_name: str = Field(max_length=128)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    target_entity_type: str = Field(max_length=64)
    parameter_schema: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    allowed_source_states: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    resulting_state: Optional[str] = Field(default=None, max_length=64)
    approval_policy: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    side_effect_kind: str = Field(default="none", max_length=64)
    execution_adapter: str = Field(default="noop", max_length=64)
    adapter_config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    effect_schema: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
        description=(
            "Typed graph effects applied after adapter execution. Expected "
            "shape: {'version': 1, 'effects': [...]}."
        ),
    )
    status: str = Field(default="active", max_length=32)
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    # API keys this row's work traces back to; see backend/core/auth/api_key_origin.py.
    origin_api_key_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )


register_api_key_origin(
    OntologyOperationTypeDefinition,
    content_columns=(
        "display_name",
        "description",
        "target_entity_type",
        "parameter_schema",
        "allowed_source_states",
        "resulting_state",
        "approval_policy",
        "side_effect_kind",
        "execution_adapter",
        "adapter_config",
        "effect_schema",
        "status",
    ),
)


class OntologyObjectState(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Current operational state for one ontology entity."""

    __tablename__ = "ontology_object_states"
    __table_args__ = (
        Index(
            "uq_ontology_object_state_entity",
            "tenant_id",
            "entity_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_ontology_object_state_project_type", "tenant_id", "project_id", "entity_type"),
        Index(
            "ix_ontology_object_states_project_branch_id",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    entity_type: str = Field(max_length=64)
    state: str = Field(default="new", max_length=64, index=True)
    state_context: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    updated_by_operation_run_id: Optional[uuid.UUID] = Field(default=None, index=True)
    # When the object entered ``state``. This is the dwell index -- "in state X
    # for longer than N" reads it directly -- and a denormalization of the
    # newest transition row, never the history itself. Server default so a
    # COPY-based writer that omits the column cannot violate NOT NULL.
    state_entered_at: datetime = Field(
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=text("now()"),
        ),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    # Convenience for "what did this just come from" reads. The durable answer
    # is ``ontology_object_state_transitions``; this is one hop of it.
    previous_state: Optional[str] = Field(default=None, max_length=64)
    # NULL belongs to Main; a UUID belongs to that project branch.
    project_branch_id: Optional[uuid.UUID] = Field(default=None)


class OntologyObjectStateTransition(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Append-only record of one operational state change.

    The durable history. ``domain_events`` carries the same information as a
    *notification*, but it is age-purged without a guard
    (``core/ops/tasks/retention/ontology_history.py``), so a lifecycle view
    built on it would silently lose history at the retention horizon. Events
    are for reacting; this table is for reading.

    Write-once: there is no update path. ``entered_at`` is the canonical
    timestamp.
    """

    __tablename__ = "ontology_object_state_transitions"
    __table_args__ = (
        Index(
            "ix_object_state_transitions_entity",
            "entity_id",
            "entered_at",
        ),
        Index(
            "ix_object_state_transitions_cohort",
            "tenant_id",
            "project_id",
            "to_state",
            "entered_at",
        ),
        Index(
            "ix_object_state_transitions_branch",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    entity_type: str = Field(max_length=64)
    # NULL from_state means the object entered its initial state: the ignition
    # moment, and the only transition with no predecessor.
    from_state: Optional[str] = Field(default=None, max_length=64)
    to_state: str = Field(max_length=64)
    entered_at: datetime = Field(
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=text("now()"),
        ),
        default_factory=lambda: datetime.now(timezone.utc),
    )
    #: user | operation | rule | pipeline | materialization | system
    actor_kind: str = Field(default="system", max_length=32)
    actor_id: Optional[uuid.UUID] = Field(default=None)
    operation_run_id: Optional[uuid.UUID] = Field(default=None, index=True)
    #: The event this transition was announced as, when there was one.
    source_domain_event_id: Optional[uuid.UUID] = Field(default=None)
    project_branch_id: Optional[uuid.UUID] = Field(default=None)


class OntologyOperationRun(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One proposed or executed operation against ontology objects."""

    __tablename__ = "ontology_operation_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ("
            "'draft','pending_approval','approved','executing','pending_output_review',"
            "'succeeded','failed','cancelled'"
            ")",
            name="ck_ontology_operation_run_status",
        ),
        Index("ix_ontology_operation_run_project_status", "tenant_id", "project_id", "status"),
        Index("ix_ontology_operation_run_target", "tenant_id", "target_entity_id", "status"),
        Index("ix_ontology_operation_run_type", "operation_type_id", "status"),
        Index(
            "ix_ontology_operation_run_verification_refresh",
            "project_branch_id",
            "updated_at",
            "id",
            postgresql_where=text(
                "status IN ('succeeded','failed') AND "
                "result['resource_task']['external_task']['verification_assessment'] "
                "->> 'schema' = 'lodge.engineering-verification-assessment.v1'"
            ),
        ),
        Index(
            "ix_ontology_operation_runs_project_branch_id",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
        CheckConstraint(
            "function_source_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_ontology_operation_run_function_source_sha256",
        ),
        # A retried create with the same Idempotency-Key returns the first run
        # instead of creating (and executing) a second one.
        Index(
            "ux_ontology_operation_runs_idempotency",
            "project_id",
            "proposed_by",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    operation_type_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("ontology_operation_type_definitions.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        )
    )
    #: The operation type revision the run was proposed under, and the one it
    #: executed under. Audit records: the foreign keys take no ON DELETE action,
    #: so a revision a run cites cannot disappear while the run exists. NULL on
    #: runs created before revisions were recorded, whose policy is unknown.
    operation_type_revision_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_operation_type_revisions.id"),
            nullable=True,
            index=True,
        ),
    )
    executed_operation_type_revision_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_operation_type_revisions.id"),
            nullable=True,
            index=True,
        ),
    )
    #: SHA-256 of the exact function source a function-backed run handed the
    #: sandbox. Function source is edited in place, so this is the only record
    #: of which code produced the run's result.
    function_source_sha256: Optional[str] = Field(default=None, max_length=64)
    target_entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="RESTRICT"), nullable=False, index=True)
    )
    target_entity_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    status: str = Field(default="draft", max_length=32)
    parameters: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    policy_decision: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    result: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    source_refs: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    proposed_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    proposed_by_kind: str = Field(default="user", max_length=32)
    approved_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    approved_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    executed_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    executed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    #: Who approved or rejected an agent's reported output, and when. Separate
    #: from ``approved_by``, which records the decision to run the operation at
    #: all; a run can carry both.
    output_reviewed_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    output_reviewed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    #: Set by ``cancel_operation_run`` on a run already executing. A worker
    #: polls it between steps, so cancellation is cooperative rather than a
    #: race, and terminal transitions compare-and-set on the prior status so a
    #: run cancelled mid-flight cannot later be flipped to succeeded by a
    #: worker that finished afterwards.
    cancel_requested_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    managed_pipeline_run_id: Optional[uuid.UUID] = Field(default=None, index=True)
    managed_pipeline_run_node_id: Optional[uuid.UUID] = Field(default=None, index=True)
    # NULL belongs to Main; a UUID belongs to that project branch.
    project_branch_id: Optional[uuid.UUID] = Field(default=None)
    # API keys this row's work traces back to; see backend/core/auth/api_key_origin.py.
    origin_api_key_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    #: The creator's Idempotency-Key, and the sha256 of the request it named, so
    #: a reused key with a different request is refused rather than replayed.
    #: See ``backend/modules/ontology/operations/run_request_keys.py``.
    idempotency_key: Optional[str] = Field(default=None, max_length=IDEMPOTENCY_KEY_MAX_LENGTH)
    request_digest: Optional[str] = Field(default=None, max_length=64)


register_api_key_origin(
    OntologyOperationRun,
    content_columns=(
        "status",
        "parameters",
        "approved_by",
        "executed_by",
    ),
)


class OntologyOperationEvent(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    """Append-only audit event for an operation run."""

    __tablename__ = "ontology_operation_events"
    __table_args__ = (
        CheckConstraint(
            "kind IN ("
            "'created','validated','approval_requested','approved','cancelled',"
            "'executing','succeeded','failed','rollback','correction',"
            "'edited','revision_requested'"
            ")",
            name="ck_ontology_operation_event_kind",
        ),
        Index("ix_ontology_operation_events_run", "operation_run_id", "created_at"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    operation_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("ontology_operation_runs.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    kind: str = Field(max_length=32)
    actor_user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


__all__ = [
    "OPEN_RUN_STATUSES",
    "OPERATION_ADAPTERS",
    "OPERATION_EVENT_KINDS",
    "OPERATION_RUN_STATUSES",
    "OPERATION_TYPE_STATUSES",
    "REVIEW_PENDING_RUN_STATUSES",
    "WORKER_BACKED_OPERATION_ADAPTERS",
    "OntologyObjectState",
    "OntologyOperationEvent",
    "OntologyOperationRun",
    "OntologyOperationTypeDefinition",
]
