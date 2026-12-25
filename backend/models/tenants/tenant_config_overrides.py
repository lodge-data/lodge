"""Per-tenant overrides of runtime config keys.

A tenant admin -- or a system admin acting on a tenant's behalf -- can set a
curated subset of the global runtime settings at the tenant scope. Reads
resolve ``tenant override -> global system setting -> env/code default`` (see
``backend.core.settings.tenant_store.resolve_setting``). Secret values (BYO
provider API keys) are encrypted at rest; ``is_secret`` records which rows hold
ciphertext so reads know to decrypt.

Unlike ``system_settings`` (one global row per key), this table is keyed by
``(tenant_id, key)`` with a NOT-NULL tenant, so each tenant carries its own
value and the global layer is never mutated by a per-tenant write.
"""

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin


class TenantConfigOverride(UUIDMixin, SQLModel, table=True):
    """One per-tenant override of a runtime config key."""

    __tablename__ = "tenant_config_overrides"
    __table_args__ = (
        UniqueConstraint("tenant_id", "key", name="uq_tenant_config_override_scope"),
    )

    tenant_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    key: str = Field(max_length=128)
    # Secret keys store a ciphertext string; all others store the JSON-coerced
    # value. ``is_secret`` tells reads which to decrypt.
    value: Any = Field(default=None, sa_column=Column(JSONB))
    is_secret: bool = Field(default=False)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_by: Optional[str] = Field(default=None, max_length=256)
