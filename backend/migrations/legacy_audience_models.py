"""Narrowing audience policies for project-owned assets.

Project roles answer what a principal may generally do.  An audience policy
answers which principals may discover and exercise those capabilities on one
specific asset.  The two decisions compose by intersection: audience grants
never add a capability the principal does not already hold.

No policy row means the asset inherits project visibility.  A policy row means
the asset is restricted to its grants, project owners, and system operators.
Those control-plane recovery principals remain subject to mandatory data
markings when the asset exposes classified ontology content.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey, Index, UniqueConstraint
from sqlmodel import Field

from backend.migrations.legacy_model_base import LegacySQLModel as SQLModel
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

AUDIENCE_PRINCIPAL_KINDS: tuple[str, ...] = ("user", "group", "role")


class AssetAudiencePolicy(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """The presence of this row makes one asset audience-restricted."""

    __tablename__ = "asset_audience_policies"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "asset_kind",
            "asset_id",
            name="uq_asset_audience_policy_asset",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_asset_audience_policy_project",
            "tenant_id",
            "project_id",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID = Field()
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
    updated_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class AssetAudienceGrant(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One user, group, or role admitted by an asset audience policy."""

    __tablename__ = "asset_audience_grants"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint(
            "policy_id",
            "principal_kind",
            "principal_id",
            name="uq_asset_audience_grant_principal",
        ),
        Index("ix_asset_audience_grant_policy", "policy_id"),
        Index(
            "ix_asset_audience_grant_principal",
            "tenant_id",
            "principal_kind",
            "principal_id",
        ),
        CheckConstraint(
            f"principal_kind IN ({', '.join(repr(kind) for kind in AUDIENCE_PRINCIPAL_KINDS)})",
            name="ck_asset_audience_grant_principal_kind",
        ),
    )

    policy_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("asset_audience_policies.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    principal_kind: str = Field(max_length=16)
    # Polymorphic by principal_kind.  Service validation resolves this id in
    # the active tenant before insert; a database FK cannot target three tables.
    principal_id: uuid.UUID = Field()
    added_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


__all__ = [
    "AUDIENCE_PRINCIPAL_KINDS",
    "AssetAudienceGrant",
    "AssetAudiencePolicy",
]
