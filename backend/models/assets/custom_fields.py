"""Admin-defined custom fields per asset kind, plus per-asset values.

Two tables cooperate:

- :class:`AssetCustomFieldSchema` — admin-managed field definitions
  (``asset_kind``, ``field_name``, ``field_type``, ``required``,
  optional select ``options``). Tenant-scoped so each tenant can
  define its own schema independently.
- :class:`AssetCustomFieldValue` — a user-set value for one
  ``(project_id, asset_kind, asset_id, field_name)`` triple. The
  value is JSON so we don't have to add a column per type; the write
  path validates it against the schema row.

When a schema row is deleted, the matching value rows are orphaned
but not purged — keeping history cheap; admins can sweep later.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any, Optional

from pydantic import field_validator
from sqlalchemy import Column, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models._validators import trim_required
from backend.models.assets.kinds import AssetKind
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

_FIELD_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class AssetCustomFieldType(StrEnum):
    """Supported value types for a custom field.

    Kept deliberately small. A new type needs a corresponding
    validation branch in :func:`_coerce_value` — don't extend the
    enum without extending the validator."""

    TEXT = "text"
    NUMBER = "number"
    BOOLEAN = "boolean"
    SELECT = "select"


class AssetCustomFieldSchema(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One admin-defined custom field for a given asset kind."""

    __tablename__ = "asset_custom_field_schemas"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "asset_kind",
            "field_name",
            name="uq_asset_cf_schema_kind_field",
            # Treat NULL tenant_id as distinct-equal so pre-multitenancy
            # rows (all NULL) still enforce the "one field per kind"
            # invariant. Requires Postgres 15+.
            postgresql_nulls_not_distinct=True,
        ),
    )

    asset_kind: str = Field(max_length=64)
    field_name: str = Field(max_length=64)
    field_type: str = Field(max_length=16)
    required: bool = Field(default=False)
    options: Optional[list[str]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    display_order: int = Field(default=0)
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


class AssetCustomFieldValue(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One user-set value for (project, asset, field)."""

    __tablename__ = "asset_custom_field_values"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "project_branch_id",
            "asset_kind",
            "asset_id",
            "field_name",
            name="uq_asset_cf_value_asset_field",
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID = Field()
    field_name: str = Field(max_length=64)
    value: Any = Field(sa_column=Column(JSONB, nullable=True))
    updated_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)


# ---------------------------------------------------------------------------
# Request / response schemas
# ---------------------------------------------------------------------------


class AssetCustomFieldSchemaCreate(SQLModel):
    """Admin request body to create a custom field definition."""

    asset_kind: AssetKind
    field_name: str = Field(min_length=1, max_length=64)
    field_type: AssetCustomFieldType
    required: bool = False
    options: Optional[list[str]] = None
    display_order: int = 0

    @field_validator("field_name")
    @classmethod
    def _check_field_name(cls, value: str) -> str:
        trimmed = trim_required(value, "field_name")
        if not _FIELD_NAME_RE.match(trimmed):
            raise ValueError("field_name must be snake_case (lowercase, digits, underscores)")
        return trimmed

    @field_validator("options")
    @classmethod
    def _check_options(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if value is None:
            return None
        cleaned = [trim_required(o, "option") for o in value]
        if len(cleaned) != len(set(cleaned)):
            raise ValueError("options must be unique")
        return cleaned


class AssetCustomFieldSchemaRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    asset_kind: str
    field_name: str
    field_type: str
    required: bool
    options: Optional[list[str]]
    display_order: int
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


class AssetCustomFieldValueUpsert(SQLModel):
    """User request body to set a value for one field on one asset."""

    asset_kind: AssetKind
    asset_id: uuid.UUID
    field_name: str = Field(min_length=1, max_length=64)
    value: Any = None


class AssetCustomFieldValueRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    field_name: str
    value: Any
    updated_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


class AssetCustomFieldBundle(SQLModel):
    """Combined schema + current values for one asset — the shape the
    detail-page editor consumes in a single round-trip.

    ``fields`` names the list of schema rows (not ``schema``) because
    that attribute is reserved by SQLModel's base class."""

    fields: list[AssetCustomFieldSchemaRead]
    values: list[AssetCustomFieldValueRead]
