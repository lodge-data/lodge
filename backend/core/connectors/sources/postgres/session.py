"""Open a read-only session on a customer's Postgres database."""

from __future__ import annotations

from typing import Any

from backend.config import settings
from backend.core.connectors.sources.postgres.errors import PostgresConfigError


def _reachable_address(host: str) -> str | None:
    """The address to dial for ``host``, or ``None`` to let the driver resolve it.

    Where anyone can sign up, a person could name one of Lodge's own servers as
    their database, so there only a public address is dialled, and it is the one
    that was checked. An installation a company runs for itself reaches the
    databases on its own network.
    """

    if not settings.self_serve_enabled:
        return None
    from lodge_egress import is_blocked_address, resolve_addresses

    try:
        addresses = resolve_addresses(host)
    except OSError:
        addresses = []
    if (
        host.startswith("/")
        or not addresses
        or any(is_blocked_address(address) for address in addresses)
    ):
        raise PostgresConfigError(
            "Lodge cannot reach this database from the internet. "
            "Use the address your database host gives for outside connections."
        )
    return addresses[0]


def open_read_only(*, host: str, port: int, database: str, username: str, password: str) -> Any:
    """A psycopg2 connection that can only read, with a statement timeout.

    Deferred import so scheduler startup doesn't pull in psycopg2 unless a
    Postgres connector actually runs.
    """
    import psycopg2

    address = _reachable_address(host)
    connection = psycopg2.connect(
        host=host,
        port=port,
        dbname=database,
        user=username,
        password=password,
        connect_timeout=10,
        **({"hostaddr": address} if address is not None else {}),
    )
    connection.set_session(readonly=True, autocommit=False)
    with connection.cursor() as cursor:
        # Session-level statement timeout. Applied to every query
        # issued on this connection. Default 30s.
        cursor.execute(
            "SET statement_timeout = %s",
            (f"{settings.connector_postgres_statement_timeout_seconds}s",),
        )
    connection.commit()
    return connection


__all__ = ["open_read_only"]
