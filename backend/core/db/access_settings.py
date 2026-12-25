"""Stamp the caller's identity onto every Postgres transaction.

Row-level security policies decide visibility from three transaction-local
settings: ``lodge.tenant_id``, ``lodge.principal_kind`` and
``lodge.principal_id``. This module keeps them equal to the ambient request or
job context for every statement that reaches Postgres, whatever path issued it:
ORM sessions, ``text()`` SQL, Core connections, and raw driver work such as COPY
that starts from ``session.connection()``.

Stamping is lazy and self-correcting. Before each statement the current context
is compared with the values last stamped on that connection's transaction, and
the settings are written again only when they differ. A new transaction, a
rolled-back savepoint, and a ``tenant_scope`` entered mid-transaction all
re-stamp automatically, so no call site has to remember to do it.

Settings are written with ``set_config(..., is_local => true)`` so they end with
the transaction that set them: a later transaction on the same pooled
connection starts with empty values and fails closed under a policy, rather
than inheriting the previous caller's identity. Autocommit connections have no
enclosing transaction, so they are stamped at session level and cleared when
the connection returns to the pool.
"""

from __future__ import annotations

import uuid
from typing import Any

from psycopg2.extensions import TRANSACTION_STATUS_INERROR
from sqlalchemy import event
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import Pool

from backend.core.db.statement_budget import apply_statement_budget
from backend.core.middleware.library_context import (
    get_library_destination,
    get_library_folder,
    get_library_owner,
)
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.middleware.view_as_context import active_view_as

_STAMP_SQL = (
    "SELECT set_config('lodge.tenant_id', %s, %s), "
    "set_config('lodge.principal_kind', %s, %s), "
    "set_config('lodge.principal_id', %s, %s), "
    "set_config('lodge.library_folder_id', %s, %s), "
    "set_config('lodge.library_destination', %s, %s), "
    "set_config('lodge.library_owner_id', %s, %s), "
    "set_config('lodge.viewer_project_id', %s, %s), "
    "set_config('lodge.viewer_publication_id', %s, %s)"
)
# Viewing as someone changes nothing: the transaction refuses every write
# whatever path issues it. Read only may be turned on at any point of a
# transaction and ends with it, but never back off, so outside a view the
# transaction keeps the mode it has. An autocommit connection carries the
# default at session level, written both ways so a later caller on the same
# connection never inherits it.
_READ_ONLY_LOCAL = (
    ", set_config('transaction_read_only', "
    "CASE WHEN %s = '' THEN current_setting('transaction_read_only') ELSE 'on' END, true)"
)
_READ_ONLY_SESSION = (
    ", set_config('default_transaction_read_only', "
    "CASE WHEN %s = '' THEN 'off' ELSE 'on' END, false)"
)
# Values last stamped on a connection's current transaction. Cleared whenever
# that transaction (or a savepoint that may have carried the stamp) ends.
_STAMPED_KEY = "lodge_access_settings"
# Set when an autocommit connection was stamped at session level, so checkin
# knows to clear values that would otherwise outlive the caller.
_SESSION_LEVEL_KEY = "lodge_access_settings_session_level"


def current_access_settings() -> tuple[str, str, str]:
    """The setting values the ambient context requires, as Postgres text."""
    tenant_id: uuid.UUID | None = get_tenant_id()
    principal = get_access_principal()
    return (
        str(tenant_id) if tenant_id is not None else "",
        principal.kind if principal is not None else "",
        principal.principal_id if principal is not None else "",
    )


def _stamped_values() -> tuple[str, str, str, str, str, str, str, str, str]:
    """The identity settings, where new assets land in the Library, and view-as."""
    folder = get_library_folder()
    owner = get_library_owner()
    view = active_view_as()
    principal = get_access_principal()
    viewer_project = principal.viewer_project_id if principal is not None else None
    viewer_publication = principal.viewer_publication_id if principal is not None else None
    return (
        *current_access_settings(),
        str(folder) if folder is not None else "",
        "personal" if get_library_destination() == "personal" else "",
        str(owner) if owner is not None else "",
        str(viewer_project) if viewer_project is not None else "",
        str(viewer_publication) if viewer_publication is not None else "",
        str(view.session_id) if view is not None else "",
    )


def _is_postgres(dbapi_connection: Any) -> bool:
    return type(dbapi_connection).__module__.startswith("psycopg2")


def _write(dbapi_connection: Any, values: tuple[str, ...], *, local: bool) -> None:
    identity, view_as = values[:8], values[8]
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(
            _STAMP_SQL + (_READ_ONLY_LOCAL if local else _READ_ONLY_SESSION),
            (*(item for value in identity for item in (value, local)), view_as),
        )
    finally:
        cursor.close()


def _stamp(dbapi_connection: Any, info: dict[str, Any]) -> None:
    values = _stamped_values()
    if info.get(_STAMPED_KEY) == values:
        return
    if dbapi_connection.get_transaction_status() == TRANSACTION_STATUS_INERROR:
        # An aborted transaction accepts only ROLLBACK (to a savepoint or
        # entirely); stamping would fail and mask the original error. The
        # rollback itself needs no identity, and the next statement re-stamps.
        return
    if getattr(dbapi_connection, "autocommit", False):
        _write(dbapi_connection, values, local=False)
        info[_SESSION_LEVEL_KEY] = True
    else:
        _write(dbapi_connection, values, local=True)
    info[_STAMPED_KEY] = values


def stamp_connection(connection: Connection) -> None:
    """Stamp ``connection``'s current transaction if its context changed.

    Runs before every statement SQLAlchemy executes and when a session begins
    a transaction, which also covers raw driver work (COPY) issued through
    ``session.connection()`` as the first statement of a transaction.
    """
    dbapi_connection = connection.connection.dbapi_connection
    if dbapi_connection is not None and _is_postgres(dbapi_connection):
        _stamp(dbapi_connection, connection.info)


def _before_cursor_execute(conn: Connection, cursor: Any, statement: str, *args: Any) -> None:
    # SQLAlchemy fires ``rollback_savepoint`` before it sends the rollback, so a
    # stamp written here would land inside the savepoint being undone and leave
    # the cache naming an identity the transaction no longer has.
    if statement.startswith("ROLLBACK TO SAVEPOINT"):
        return
    stamp_connection(conn)


def _forget_stamp(conn: Connection, *args: Any) -> None:
    # An invalidated connection (an exception interrupted a statement) has no
    # DBAPI connection to revalidate, and touching ``info`` would raise over
    # the original error. Its replacement starts with an empty ``info``.
    if conn.invalidated:
        return
    conn.info.pop(_STAMPED_KEY, None)


def _after_session_begin(session: Session, transaction: Any, connection: Connection) -> None:
    apply_statement_budget(connection)
    stamp_connection(connection)


def _on_checkin(dbapi_connection: Any, connection_record: Any) -> None:
    info = connection_record.info
    info.pop(_STAMPED_KEY, None)
    if not info.pop(_SESSION_LEVEL_KEY, False) or not _is_postgres(dbapi_connection):
        return
    _write(dbapi_connection, ("",) * 9, local=False)
    if not getattr(dbapi_connection, "autocommit", False):
        dbapi_connection.commit()


# Class-level listeners apply to every engine, session, and pool in the
# process. Importing this module installs them; ``backend.core.db.session``
# and the worker and scheduler entry points import it before opening any
# connection.
event.listen(Engine, "before_cursor_execute", _before_cursor_execute)
for _transaction_end in ("commit", "rollback", "rollback_savepoint"):
    event.listen(Engine, _transaction_end, _forget_stamp)
event.listen(Session, "after_begin", _after_session_begin)
event.listen(Pool, "checkin", _on_checkin)
