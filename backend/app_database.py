"""Database engine and migration helpers for the API app."""

from __future__ import annotations

import logging
import os
import re

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from sqlalchemy import event
from sqlmodel import Session, create_engine

from backend.config import settings
from backend.core.clients.pg_keepalives import PG_KEEPALIVE_CONNECT_ARGS
from backend.core.db.role_validation import check_connection_role
from backend.core.db.urls import owner_database_url
from backend.migrations.release import startup_target

logger = logging.getLogger(__name__)

# SQLModel Session requires a synchronous driver.
sync_database_url = settings.database_url.replace("+asyncpg", "")


def _engine(pool_size: int, max_overflow: int, pool_timeout: float):
    result = create_engine(
        sync_database_url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        echo=settings.database_echo,
        # Self-healing pool: a Postgres restart or an operator terminating aged
        # idle backends must surface as a transparent reconnect, not a one-off
        # request failure per stale pooled connection.
        pool_pre_ping=True,
        # Keep active backends and their query plans warm. PostgreSQL expires
        # idle sessions; pre-ping replaces those connections on their next use.
        pool_use_lifo=True,
        # Pre-ping cannot save a connection that dies MID-session (Azure's LB
        # drops idle TCP after minutes); keepalives keep held sessions alive.
        connect_args=PG_KEEPALIVE_CONNECT_ARGS,
    )
    if not settings.debug:
        event.listen(result, "connect", _check_runtime_role)
    return result


def _check_runtime_role(connection, record) -> None:
    check_connection_role(connection, system=False)


engine = _engine(
    settings.database_pool_size, settings.database_max_overflow, settings.database_pool_timeout
)
# The pool behind ``get_control_session``. SQLAlchemy connects lazily, so a
# process that never registers ``control_session_factory`` opens nothing here.
control_engine = _engine(
    settings.database_control_pool_size,
    settings.database_control_max_overflow,
    settings.database_control_pool_timeout,
)


def session_factory() -> Session:
    return Session(engine)


def control_session_factory() -> Session:
    return Session(control_engine)


def run_migrations() -> None:
    """Prepare compatible production schema; local development also activates it."""
    # Locate alembic.ini relative to this file. In-container the working
    # directory is /app so we resolve via the backend package path.
    ini_path = os.path.join(os.path.dirname(__file__), "alembic.ini")
    alembic_cfg = AlembicConfig(ini_path)

    # Override the script_location so Alembic finds the migrations dir
    # regardless of the current working directory.
    migrations_dir = os.path.join(os.path.dirname(__file__), "migrations")
    alembic_cfg.set_main_option("script_location", migrations_dir)

    # Migrations run as the table owner; the runtime role may be a non-owner.
    alembic_cfg.set_main_option("sqlalchemy.url", owner_database_url().replace("%", "%%"))

    if settings.debug:
        alembic_command.upgrade(alembic_cfg, "head")
        _ensure_local_runtime_role()
        return
    target = startup_target(alembic_cfg)
    if target is None:
        logger.warning(
            "The database is at a revision a newer release prepared; "
            "this release has nothing to migrate and serves the prepared schema"
        )
        return
    alembic_command.upgrade(alembic_cfg, target)


def _ensure_local_runtime_role() -> None:
    """Create the runtime role a local URL switches to, so a fresh database boots.

    Local development connects as the owner and switches to the non-owner role
    with ``options=-c role=<name>``, as ``scripts/dev-local-env.sh`` sets up.
    Production provisions its login role separately and never reaches this.
    """
    from urllib.parse import parse_qs, unquote, urlsplit

    from sqlalchemy.pool import NullPool

    from backend.core.db.app_role import provision_app_role

    options = parse_qs(urlsplit(settings.database_url).query).get("options", [])
    roles = re.findall(r"-c\s*role=([A-Za-z_][A-Za-z0-9_]*)", unquote(" ".join(options)))
    if not roles:
        return
    owner = create_engine(owner_database_url(), poolclass=NullPool)
    try:
        provision_app_role(owner, roles[-1], None)
    finally:
        owner.dispose()
