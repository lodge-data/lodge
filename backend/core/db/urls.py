"""Which database URL acts as which role.

``database_url`` is the runtime role; on deployments that enforce row-level
security it is a non-owner. ``database_migration_url`` is the schema owner,
used for migrations, owner-privileged maintenance, and bootstrapping schema
objects. ``backup_database_url`` is the role pg_dump connects as, falling back
to the owner. Empty means the deployment has no separate runtime role, so
the owner is ``database_url`` itself. This is the only place that rule lives.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from backend.config import settings

if TYPE_CHECKING:
    from backend.config import Settings


def owner_database_url(cfg: Settings | None = None) -> str:
    """Synchronous SQLAlchemy URL for the schema owner."""
    cfg = cfg or settings
    return (cfg.database_migration_url or cfg.database_url).replace("+asyncpg", "")


def backup_database_url(cfg: Settings | None = None) -> str:
    """Synchronous SQLAlchemy URL for the role pg_dump connects as."""
    cfg = cfg or settings
    return (cfg.backup_database_url or owner_database_url(cfg)).replace("+asyncpg", "")
