"""Audit log for user-facing and administrative actions.

Purpose: satisfy the compliance and traceability requirements of
grant-funded research deployments. 45 CFR 164.312(b) and equivalent
policies require a record of who did what and when for systems
handling research or subject data.

Distinct from `PipelineAuditEntry`, which logs per-item decisions
inside a pipeline run (processed / skipped / failed). `AuditLog`
records user intent at the system boundary: logins, admin mutations,
deletions, config edits, backup operations.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class AuditLog(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """A single auditable action recorded at the API or admin boundary."""

    __tablename__ = "audit_log"

    # Who
    # Immutable identity snapshot, deliberately not a foreign key. The original
    # FK used ON DELETE SET NULL, which rewrote historical rows when a user was
    # deleted and invalidated the row's audit hash.
    actor_user_id: Optional[uuid.UUID] = Field(default=None, index=True)
    actor_email: Optional[str] = Field(default=None, max_length=320, index=True)

    # What
    event_type: str = Field(max_length=64, index=True)
    # "login.success", "login.failure", "logout",
    # "admin.user.create", "admin.user.update", "admin.user.delete",
    # "admin.config.update",
    # "document.delete", "project.delete",
    # "backup.create", "backup.delete", "backup.upload", "backup.download"

    outcome: str = Field(default="success", max_length=16, index=True)
    # "success", "failure", "denied"

    # Context
    target_type: Optional[str] = Field(default=None, max_length=64, index=True)
    # "user", "project", "document", "backup", "config_key", ...

    target_id: Optional[str] = Field(default=None, max_length=256, index=True)
    # Stringified identifier; UUID, email, filename, etc.

    # Request metadata
    ip_address: Optional[str] = Field(default=None, max_length=64)
    user_agent: Optional[str] = Field(default=None, max_length=512)

    # Arbitrary event-specific payload (what changed, error reason, etc.)
    # Must never contain secrets, passwords, or raw tokens.
    details: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB))

    # Append-only hash chain. ``prev_hash`` is the
    # ``row_hash`` of the preceding row in insertion order, or
    # NULL for the first row in the chain. ``row_hash`` is
    # SHA-256 hex of ``prev_hash || canonical(row)`` computed
    # inside ``record_event`` under a transaction-scoped
    # advisory lock. Tampering (mutated payload, deleted row,
    # inserted row) surfaces via :func:`audit_chain.verify_chain`.
    # ``row_hash`` is NOT NULL after migration 0076 — every row
    # must carry a computed hash, enforced at the schema level
    # so a raw INSERT can't bypass the chain. The Optional
    # typing here keeps pre-commit construction valid (the
    # attribute is populated before flush).
    prev_hash: Optional[str] = Field(default=None, max_length=64)
    row_hash: Optional[str] = Field(default=None, max_length=64, nullable=False)


class AuditLogRead(SQLModel):
    """Response shape for GET /admin/audit."""

    id: uuid.UUID
    created_at: datetime
    actor_user_id: Optional[uuid.UUID]
    actor_email: Optional[str]
    event_type: str
    outcome: str
    target_type: Optional[str]
    target_id: Optional[str]
    ip_address: Optional[str]
    user_agent: Optional[str]
    details: dict[str, Any]
    prev_hash: Optional[str]
    row_hash: Optional[str]
