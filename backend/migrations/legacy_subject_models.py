"""Verified subject identities and mandatory row-scope policy.

Subject scope is deliberately separate from role capabilities and mandatory
markings.  A capability answers whether a principal may perform an operation;
a subject policy narrows which records that operation may reach.  Markings then
apply classification/clearance checks to the surviving records.

The stored subject value is normalized in the identity namespace shared with
ontology identifier claims.  It is sensitive authorization material: public
serializers must expose it only to tenant security administrators, and audit
events record counts and stable row ids rather than the value itself.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field

from backend.migrations.legacy_model_base import LegacySQLModel as SQLModel
from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

SUBJECT_BINDING_SOURCES: tuple[str, ...] = ("manual", "external_id", "import", "scim")
SUBJECT_RULE_SOURCES: tuple[str, ...] = ("property", "identifier_claim")
SUBJECT_ASSIGNMENT_ORIGINS: tuple[str, ...] = (
    "rule",
    "derived",
    "reconciled",
    "import",
)
SUBJECT_SCOPE_DIMENSIONS: tuple[str, ...] = (
    "read",
    "write",
    "export",
    "embed",
    "agent",
    "aggregate",
)
SUBJECT_RECONCILIATION_STATUSES: tuple[str, ...] = (
    "queued",
    "running",
    "cancelling",
    "cancelled",
    "succeeded",
    "failed",
)


class PrincipalSubjectBinding(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """One administrator-verified identity or organisational scope for a user."""

    __tablename__ = "principal_subject_bindings"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "user_id",
            "namespace_id",
            "normalized_value",
            name="uq_principal_subject_binding_identity",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_principal_subject_binding_lookup",
            "tenant_id",
            "user_id",
            "namespace_id",
            "active",
        ),
        Index("ix_principal_subject_binding_namespace_value", "namespace_id", "normalized_value"),
        CheckConstraint(
            f"source IN ({', '.join(repr(value) for value in SUBJECT_BINDING_SOURCES)})",
            name="ck_principal_subject_binding_source",
        ),
        CheckConstraint(
            "length(btrim(normalized_value)) > 0",
            name="ck_principal_subject_binding_value_present",
        ),
    )

    user_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    )
    namespace_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("identity_namespaces.id", ondelete="RESTRICT"), nullable=False),
    )
    namespace_name: str = Field(max_length=80)
    normalized_value: str = Field(max_length=512)
    source: str = Field(default="manual", max_length=32)
    active: bool = Field(default=True, sa_column_kwargs={"server_default": "true"})
    verified_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
    )
    justification: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class SubjectIdentityRule(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """How one ontology entity type emits subject assignments.

    ``property`` rules read one JSON property.  ``identifier_claim`` rules use
    the already-normalized active identifier claim rows for the entity.  Rules
    are project scoped because entity type names and property semantics belong
    to a project's ontology.
    """

    __tablename__ = "subject_identity_rules"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "entity_type",
            "namespace_id",
            name="uq_subject_identity_rule_type_namespace",
        ),
        Index("ix_subject_identity_rule_project_type", "project_id", "entity_type", "active"),
        Index("ix_subject_identity_rule_namespace", "namespace_id"),
        CheckConstraint(
            f"source_kind IN ({', '.join(repr(value) for value in SUBJECT_RULE_SOURCES)})",
            name="ck_subject_identity_rule_source_kind",
        ),
        CheckConstraint(
            "(source_kind = 'property' AND property_name IS NOT NULL) OR "
            "(source_kind = 'identifier_claim' AND property_name IS NULL)",
            name="ck_subject_identity_rule_property_shape",
        ),
        CheckConstraint(
            "property_name IS NULL OR length(btrim(property_name)) > 0",
            name="ck_subject_identity_rule_property_present",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    entity_type: str = Field(max_length=64)
    source_kind: str = Field(max_length=32)
    property_name: Optional[str] = Field(default=None, max_length=256)
    namespace_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("identity_namespaces.id", ondelete="RESTRICT"), nullable=False),
    )
    namespace_name: str = Field(max_length=80)
    active: bool = Field(default=True, sa_column_kwargs={"server_default": "true"})
    created_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
    )


class SubjectAssignment(
    UUIDMixin,
    TenantMixin,
    TimestampMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """A normalized subject scope attached to an ontology entity.

    Assignments follow their entity into an exact project branch. A branch
    cannot inherit a stale Main identity after changing identity evidence.
    """

    __tablename__ = "subject_assignments"
    __table_args__ = (
        UniqueConstraint(
            "target_kind",
            "target_id",
            "namespace_id",
            "normalized_value",
            "project_branch_id",
            name="uq_subject_assignment_target_value",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_subject_assignment_target",
            "target_kind",
            "target_id",
            "namespace_id",
            "project_branch_id",
        ),
        Index(
            "ix_subject_assignment_scope_lookup",
            "tenant_id",
            "project_id",
            "namespace_id",
            "normalized_value",
        ),
        Index("ix_subject_assignment_rule", "rule_id"),
        Index("ix_subject_assignment_parent", "parent_assignment_id"),
        Index("ix_subject_assignment_source_edge", "source_edge_id"),
        CheckConstraint("target_kind = 'entity'", name="ck_subject_assignment_target_kind"),
        CheckConstraint(
            f"origin IN ({', '.join(repr(value) for value in SUBJECT_ASSIGNMENT_ORIGINS)})",
            name="ck_subject_assignment_origin",
        ),
        CheckConstraint(
            "length(btrim(normalized_value)) > 0",
            name="ck_subject_assignment_value_present",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    target_kind: str = Field(default="entity", max_length=32)
    target_id: uuid.UUID = Field()
    namespace_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("identity_namespaces.id", ondelete="RESTRICT"), nullable=False),
    )
    namespace_name: str = Field(max_length=80)
    normalized_value: str = Field(max_length=512)
    origin: str = Field(max_length=32)
    rule_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("subject_identity_rules.id", ondelete="CASCADE"), nullable=True
        ),
    )
    parent_assignment_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("subject_assignments.id", ondelete="CASCADE"), nullable=True),
    )
    source_edge_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("asset_edges.id", ondelete="CASCADE"), nullable=True),
    )


class SubjectScopePolicy(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """Role-specific mandatory row scope for one ontology entity type."""

    __tablename__ = "subject_scope_policies"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "role_id",
            "entity_type",
            name="uq_subject_scope_policy_role_type",
        ),
        Index("ix_subject_scope_policy_project_type", "project_id", "entity_type", "active"),
        Index("ix_subject_scope_policy_role", "role_id"),
        Index("ix_subject_scope_policy_namespace", "namespace_id"),
        CheckConstraint(
            "blocks_read OR blocks_write OR blocks_export OR blocks_embed OR "
            "blocks_agent OR blocks_aggregate",
            name="ck_subject_scope_policy_has_dimension",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    role_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("role_definitions.id", ondelete="RESTRICT"), nullable=False),
    )
    entity_type: str = Field(max_length=64)
    namespace_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("identity_namespaces.id", ondelete="RESTRICT"), nullable=False),
    )
    namespace_name: str = Field(max_length=80)
    blocks_read: bool = Field(default=True, sa_column_kwargs={"server_default": "true"})
    blocks_write: bool = Field(default=True, sa_column_kwargs={"server_default": "true"})
    blocks_export: bool = Field(default=True, sa_column_kwargs={"server_default": "true"})
    blocks_embed: bool = Field(default=True, sa_column_kwargs={"server_default": "true"})
    blocks_agent: bool = Field(default=True, sa_column_kwargs={"server_default": "true"})
    blocks_aggregate: bool = Field(default=True, sa_column_kwargs={"server_default": "true"})
    active: bool = Field(default=True, sa_column_kwargs={"server_default": "true"})
    created_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
    )


class SubjectReconciliationRun(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """Durable, cancellable materialization of source rules and lineage scope."""

    __tablename__ = "subject_reconciliation_runs"
    __table_args__ = (
        Index("ix_subject_reconciliation_run_project_created", "project_id", "created_at"),
        Index("ix_subject_reconciliation_run_status", "status"),
        Index(
            "uq_subject_reconciliation_run_active_project",
            "project_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running', 'cancelling')"),
        ),
        CheckConstraint(
            f"status IN ({', '.join(repr(value) for value in SUBJECT_RECONCILIATION_STATUSES)})",
            name="ck_subject_reconciliation_run_status",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    status: str = Field(default="queued", max_length=32, index=True)
    progress_phase: str = Field(default="queued", max_length=64)
    progress_completed: int = Field(default=0)
    progress_total: Optional[int] = Field(default=None)
    assignments_created: int = Field(default=0)
    assignments_removed: int = Field(default=0)
    error_message: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    cancel_requested_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    started_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    finished_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    requested_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
    )
    progress_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


__all__ = [
    "PrincipalSubjectBinding",
    "SUBJECT_ASSIGNMENT_ORIGINS",
    "SUBJECT_BINDING_SOURCES",
    "SUBJECT_RECONCILIATION_STATUSES",
    "SUBJECT_RULE_SOURCES",
    "SUBJECT_SCOPE_DIMENSIONS",
    "SubjectAssignment",
    "SubjectIdentityRule",
    "SubjectReconciliationRun",
    "SubjectScopePolicy",
]
