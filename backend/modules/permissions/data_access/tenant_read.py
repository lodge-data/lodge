"""Read every project of the tenant for a route a tenant capability gates.

A person holding a tenant capability (``tenant.retention.manage`` and the like)
runs reports and maintenance across the tenant's projects without being a member
of them. After the route's own capability check passes, this module signs a
short-lived assertion for one database transaction. The database re-checks that
the person holds the capability and records a receipt, and the project-read
policy then admits every project of the tenant to that person for the rest of
the transaction. Project SQL run as the runtime role cannot sign, so it cannot
obtain a receipt.

``enter_tenant_capability_read`` makes the engine hook below re-authorize at the
start of every transaction a session opens, so a route that commits in batches
keeps its reach.
"""

from __future__ import annotations

import uuid
from typing import Any

from psycopg2.errors import InsufficientPrivilege
from psycopg2.extensions import TRANSACTION_STATUS_IDLE, TRANSACTION_STATUS_INTRANS
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.db import access_settings
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.middleware.tenant_read_context import TenantRead, get_tenant_read, set_tenant_read

AUDIENCE = "lodge-db:tenant-capability-read"


class TenantCapabilityRevoked(Exception):
    """The person no longer holds the capability a request began with.

    Raised when the database refuses a receipt mid-request. The API answers it
    as the same 403 the capability check gives.
    """

    def __init__(self, capability: str) -> None:
        super().__init__(f"This action requires the {capability} capability")
        self.capability = capability


def enter_tenant_capability_read(actor_user_id: uuid.UUID, capability: str) -> None:
    """Authorize every transaction this request opens from here on."""
    set_tenant_read(TenantRead(actor_user_id, capability))


# The transaction the receipt was registered in, per connection. Cleared with the
# identity stamp whenever a transaction (or a savepoint that may have carried it) ends.
_REGISTERED_KEY = "lodge_tenant_read_registered"


def _register(conn: Connection, cursor: Any, statement: str) -> None:
    """Register this transaction's receipt before the statement that needs it runs."""
    read = get_tenant_read()
    if read is None or statement.startswith("ROLLBACK TO SAVEPOINT"):
        return
    dbapi = conn.connection.dbapi_connection
    if (
        dbapi is None
        or conn.dialect.name != "postgresql"
        or getattr(dbapi, "autocommit", False)
        or dbapi.get_transaction_status()
        not in (TRANSACTION_STATUS_IDLE, TRANSACTION_STATUS_INTRANS)
    ):
        return
    # Only the person the route authorized: a session opened for another principal
    # (a worker, a nested scope) is not theirs to widen.
    principal = get_access_principal()
    if (
        principal is None
        or principal.kind != "user"
        or principal.principal_id != str(read.actor_user_id)
    ):
        return
    marker = (read, get_tenant_id())
    if conn.info.get(_REGISTERED_KEY) == marker:
        return
    # The identity must be stamped before the database can match the receipt to it.
    access_settings.stamp_connection(conn)
    raw = dbapi.cursor()
    try:
        raw.execute("SELECT pg_current_xact_id()::text")
        transaction = raw.fetchone()
        assert transaction is not None
        tenant = get_tenant_id()
        payload, signature = sign_auth_assertion(
            AUDIENCE,
            {
                "actor": str(read.actor_user_id),
                "tenant": str(tenant) if tenant is not None else None,
                "capability": read.capability,
                "transaction": transaction[0],
            },
        )
        raw.execute("SELECT lodge_authorize_tenant_capability_read(%s, %s)", (payload, signature))
    except InsufficientPrivilege as exc:
        raise TenantCapabilityRevoked(read.capability) from exc
    finally:
        raw.close()
    conn.info[_REGISTERED_KEY] = marker


def _forget(conn: Connection, *args: Any) -> None:
    if not conn.invalidated:
        conn.info.pop(_REGISTERED_KEY, None)


# Class-level listeners, like the identity stamp they follow: importing this module
# installs them. ``access_settings`` is imported first so a statement is stamped
# before its receipt is registered.
event.listen(
    Engine,
    "before_cursor_execute",
    lambda conn, cursor, statement, *a: _register(conn, cursor, statement),
)
for _transaction_end in ("commit", "rollback", "rollback_savepoint"):
    event.listen(Engine, _transaction_end, _forget)

__all__ = ["AUDIENCE", "TenantCapabilityRevoked", "enter_tenant_capability_read"]
