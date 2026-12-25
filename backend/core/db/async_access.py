"""Stamp asyncpg checkouts and let its pool reset clear every released identity."""

from __future__ import annotations

from typing import Any

from backend.config import settings
from backend.core.db.access_settings import current_access_settings
from backend.core.db.role_validation import ROLE_STATE_SQL, validate_role_state
from backend.core.middleware.view_as_context import active_view_as


async def initialize_runtime_connection(connection: Any) -> None:
    if settings.debug:
        return
    state = await connection.fetchrow(ROLE_STATE_SQL)
    if state is None:
        raise RuntimeError("cannot verify runtime vector database role")
    validate_role_state(tuple(state), system=False)


async def setup_access_connection(connection: Any) -> None:
    tenant, kind, principal = current_access_settings()
    # Viewing as someone changes nothing here either (see ``access_settings``).
    read_only = "on" if active_view_as() is not None else "off"
    await connection.execute(
        "SELECT set_config('lodge.tenant_id', $1, false), "
        "set_config('lodge.principal_kind', $2, false), "
        "set_config('lodge.principal_id', $3, false), "
        "set_config('default_transaction_read_only', $4, false)",
        tenant,
        kind,
        principal,
        read_only,
    )
