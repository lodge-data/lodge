"""Identity namespace and identifier-claim table models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

import sqlalchemy as sa
from sqlalchemy import Boolean, Column, Float, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin
from backend.models.knowledge.identity_resolution_constants import IDENTIFIER_CLAIM_UNVALIDATED


class IdentityNamespace(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Source-agnostic identifier namespace such as DOI, ORCID, NCT, or ROR."""

    __tablename__ = "identity_namespaces"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "name",
            name="uq_identity_namespaces_tenant_name",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_identity_namespaces_name", "name"),
    )

    name: str = Field(max_length=80)
    display_name: str = Field(max_length=160)
    description: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    value_kind: str = Field(default="string", max_length=32)
    active: bool = Field(default=True, sa_column=Column(Boolean, nullable=False))
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class EntityIdentifierClaim(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Identifier evidence emitted by pipelines or backfills.

    Rows are superseded by revocation rather than deleted. The one in-place
    writer is tabular materialization, which refreshes changed source-defined
    evidence in place. Unchanged tabular entity, contribution, and claim rows
    retain the projection/materialization that last changed their evidence;
    the completed materialization run audits unchanged re-observation.
    """

    __tablename__ = "entity_identifier_claims"
    __table_args__ = (
        Index(
            "ix_entity_identifier_claims_project_namespace_value",
            "tenant_id",
            "project_id",
            "namespace_name",
            "normalized_value",
        ),
        Index("ix_entity_identifier_claims_entity_id", "entity_id"),
        Index(
            "ix_entity_identifier_claims_contribution_nonnull",
            "ontology_entity_contribution_id",
            postgresql_where=sa.text("ontology_entity_contribution_id IS NOT NULL"),
        ),
        Index(
            "ix_id_claims_active_contribution_audit",
            "project_id",
            "tenant_id",
            "ontology_entity_contribution_id",
            postgresql_where=sa.text(
                "revoked_at IS NULL AND ontology_entity_contribution_id IS NOT NULL"
            ),
        ),
        Index(
            "ix_entity_identifier_claims_tabular_contribution_nonnull",
            "entity_tabular_contribution_id",
            postgresql_where=sa.text("entity_tabular_contribution_id IS NOT NULL"),
        ),
        Index(
            "ix_entity_identifier_claims_branch_nonnull",
            "project_branch_id",
            postgresql_where=sa.text("project_branch_id IS NOT NULL"),
        ),
        # ``network_graph_signature`` counts rows and takes
        # ``max(updated_at)`` for this project on every network graph
        # projection run; ``updated_at`` is keyed so that aggregate is an
        # index-only scan instead of a heap visit per project row.
        # ``project_branch_id`` is INCLUDEd for the network source digest
        # (0863), which also filters on the owning branch.
        Index(
            "ix_eic_graph_signature_freshness",
            "project_id",
            "tenant_id",
            "updated_at",
            postgresql_include=["project_branch_id"],
            postgresql_where=sa.text("revoked_at IS NULL"),
        ),
        Index(
            "ix_entity_identifier_claims_project_revoked_updated",
            "project_id",
            "revoked_at",
            "updated_at",
        ),
        Index(
            "ix_id_claims_active_type_ns_entity_located",
            "project_id",
            "tenant_id",
            "entity_type_name",
            "namespace_name",
            "entity_id",
            sa.text(
                "(source_locator IS NOT NULL "
                "AND source_locator != '{}'::jsonb "
                "AND source_locator != 'null'::jsonb)"
            ),
            postgresql_where=sa.text("revoked_at IS NULL AND entity_id IS NOT NULL"),
        ),
        Index(
            "ix_id_claims_active_project_entity_namespace",
            "project_id",
            "tenant_id",
            "entity_id",
            "namespace_name",
            "entity_type_name",
            postgresql_where=sa.text("revoked_at IS NULL AND entity_id IS NOT NULL"),
        ),
        Index(
            # Rerun merge probe: one lookup per staged claim (migration 0513).
            # Equality columns lead so the probe range is bounded by all of
            # them; the source provenance expressions follow so both rerun
            # matching and supersession can stay bounded when old reruns left
            # duplicate claims. The nullable scope columns trail because their
            # null-safe match is an OR, which a btree can only check, not bound
            # by (migration 0525).
            "ix_id_claims_active_source_key",
            "project_id",
            "entity_id",
            "namespace_name",
            "normalized_value",
            "source_asset_kind",
            "source_asset_id",
            sa.text("(metadata_json->>'mapping_id')"),
            sa.text("(metadata_json->>'source_column')"),
            sa.text("(source_locator->>'row_key')"),
            "tenant_id",
            "project_branch_id",
            postgresql_where=sa.text(
                "revoked_at IS NULL AND metadata_json->>'source' IN ("
                "'tabular_mapping.identity_resolution', "
                "'tabular_mapping.identity_resolution.backfill')"
            ),
        ),
        Index(
            "ix_id_claims_missing_locator_entity",
            "project_id",
            "tenant_id",
            "entity_id",
            "source_asset_kind",
            "source_asset_id",
            "entity_type_name",
            "namespace_name",
            postgresql_where=sa.text(
                "revoked_at IS NULL "
                "AND (source_locator IS NULL "
                "OR source_locator = '{}'::jsonb "
                "OR source_locator = 'null'::jsonb)"
            ),
        ),
        Index(
            "ix_id_claims_active_tabular_mapping_cleanup",
            "project_id",
            "tenant_id",
            "project_branch_id",
            "entity_type_name",
            sa.text("(metadata_json->>'mapping_id')"),
            "id",
            postgresql_where=sa.text(
                "revoked_at IS NULL "
                "AND metadata_json->>'source' IN ("
                "'tabular_mapping.identity_resolution', "
                "'tabular_mapping.identity_resolution.backfill')"
            ),
        ),
        # Duplicate blocking, hard-identifier lookups and accuracy audits group
        # by (type, namespace, value) and count entities (0276).
        Index(
            "ix_identifier_claims_project_tenant_type_ns_value_entity",
            "project_id",
            "tenant_id",
            "entity_type_name",
            "namespace_name",
            "normalized_value",
            "entity_id",
            postgresql_where=sa.text("revoked_at IS NULL AND entity_id IS NOT NULL"),
        ),
        # The projection-run FK is enforced on delete (0403).
        Index("ix_entity_identifier_claims_projection_run_id", "projection_run_id"),
    )

    # Redeclared without TenantMixin's single-column index, which the
    # migrations never built; tenant exports read the tenant-leading
    # ix_entity_identifier_claims_project_namespace_value.
    tenant_id: Optional[uuid.UUID] = Field(default=None)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    entity_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("entities.id", ondelete="SET NULL"), nullable=True),
    )
    entity_type_name: str = Field(max_length=64)
    namespace_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("identity_namespaces.id", ondelete="RESTRICT"), nullable=False),
    )
    namespace_name: str = Field(max_length=80)
    raw_value: str = Field(sa_column=Column(Text, nullable=False))
    normalized_value: str = Field(max_length=512)
    source_asset_kind: Optional[str] = Field(default=None, max_length=64)
    source_asset_id: Optional[uuid.UUID] = Field(default=None)
    source_locator: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB))
    source_materialization_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("asset_materializations.id", ondelete="SET NULL"),
            # Indexed because the FK is enforced on delete: without it, removing
            # one materialization sequentially scans this table. Six such FKs
            # turned a 2,000-row purge into a 45-minute one (migration 0403).
            index=True,
        ),
    )
    ontology_entity_contribution_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("ontology_entity_contributions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    entity_tabular_contribution_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_tabular_contributions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    projection_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("ontology_projection_runs.id", ondelete="SET NULL")),
    )
    confidence: float = Field(default=1.0, sa_column=Column(Float, nullable=False))
    validation_status: str = Field(default=IDENTIFIER_CLAIM_UNVALIDATED, max_length=32)
    revoked_at: Optional[datetime] = Field(default=None)
    revoked_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
