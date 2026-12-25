"""Per-asset permission override.

Grants a specific user a role on a specific asset that elevates above
whatever role they hold at the project level. Canonical use case: a
project *viewer* who needs *editor* access to one document, or a
collaborator outside the project who needs *viewer* access to a
single published dataset.

Resolution at call time is the UNION of the project role's capabilities
and the override's — overrides ELEVATE only; they can never reduce
access. For the built-ins that union is exactly what ``max`` by rank
used to mean, which is what keeps the behaviour identical. A project
admin is always admin on every asset in the project; an override row
granting ``viewer`` on an admin's behalf is a no-op. Downgrade is a
deliberately separate concern (asset hide / share-restrict) and is
not modeled by this table.

Polymorphic on ``(asset_kind, asset_id)`` like every other
cross-asset table; ``asset_kind`` values come from
:class:`~backend.modules.assets.AssetKind`. Writes go through the
service layer which coerces to the enum so a typoed kind can't land.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import Column, ForeignKey
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class AssetPermission(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One (asset, user, role) grant."""

    __tablename__ = "asset_permissions"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "asset_kind",
            "asset_id",
            "user_id",
            name="uq_asset_permission_asset_user",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_asset_permission_asset",
            "tenant_id",
            "asset_kind",
            "asset_id",
        ),
        Index("ix_asset_permission_user", "user_id"),
    )

    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID = Field()
    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    role_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("role_definitions.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        ),
    )
    added_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)
