"""Service account identities.

Machine identities separate from human users. A service account
has no password, no email, no admin flag — it exists to own API
keys that programmatic callers (CI, external integrations,
scheduled scripts) use to authenticate.

Split from ``User`` rather than adding a ``kind`` discriminator
because every cross-cutting `created_by` / `actor_id` column in
this codebase FKs to ``users.id``; letting non-human rows into
that space would silently let a service account appear as a
"user" in audit logs, notifications, permission lookups, and
project ownership. A separate table means service accounts are
a first-class primitive with a bounded blast radius: they can
only act via API keys, and project-ownership + member
integration is an explicit separate step handled on its own.

Storage model:
- ``name`` is free-form, tenant-unique at the application layer
  (admins see a list of names and shouldn't hit two "ci-runner"
  rows).
- ``deactivated_at`` is a timestamp, not a flag — matches the
  revoked-at convention on ApiKey. Deactivation preserves the
  row for audit + cascades to any owned API keys via the CASCADE
  FK.
- ``created_by`` is a plain UUID of the admin who created the
  row. No FK: if the creating admin is later deleted, the
  service account (and its audit trail) survives. Every admin
  action already tracks actor in audit logs.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class ServiceAccount(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """One service account (machine identity).

    Name isn't uniquely constrained — a deactivated "ci-runner"
    shouldn't block a fresh "ci-runner" from being created, and
    admins see names in the UI and resolve collisions visually.
    TenantMixin already indexes ``tenant_id``.
    """

    __tablename__ = "service_accounts"

    name: str = Field(max_length=128)
    description: Optional[str] = Field(default=None, max_length=512)
    created_by: uuid.UUID = Field(nullable=False)
    deactivated_at: Optional[datetime] = Field(default=None)
    # Default scopes assigned to keys minted FOR this
    # service account. The runtime gate uses the key's own scopes
    # at request time; this column is the template applied when an
    # admin creates a new key for the SA without specifying scopes.
    scopes: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
