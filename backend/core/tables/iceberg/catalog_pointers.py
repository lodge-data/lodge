"""Undo an Iceberg commit when the database transaction that recorded it rolls back.

The catalog commits on its own connection, before the Lodge ledger row that
names the new snapshot. If the ledger's transaction then rolls back, Iceberg's
current snapshot still includes the discarded write, and the next append or
upsert builds on it: rows Lodge never recorded reappear in every later version.
So every Iceberg commit records which metadata file the table resolved to before
and after, bound to the session's current transaction or savepoint, and a
transaction that ends without committing puts the catalog row back. A released
savepoint hands its moves to the enclosing transaction, which decides. The
discarded snapshot's files stay behind as unreferenced history.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import event, text
from sqlalchemy.orm import Session, SessionTransaction

logger = logging.getLogger(__name__)

_PENDING_KEY = "lodge_iceberg_catalog_moves"
_COMMITTED_KEY = "lodge_iceberg_catalog_committed"


@dataclass(frozen=True)
class CatalogPointer:
    """An Iceberg catalog row: which metadata file a table name resolves to."""

    namespace: str
    table: str
    location: str | None
    previous: str | None


Move = tuple[CatalogPointer, CatalogPointer]


def catalog_pointer(namespace: str, table: str) -> CatalogPointer:
    """The catalog row of ``namespace.table`` as it is now (``None`` when absent)."""

    from backend.core.tables.iceberg import get_catalog

    catalog = get_catalog()
    with catalog.engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT metadata_location, previous_metadata_location FROM iceberg_tables "
                "WHERE catalog_name = :catalog AND table_namespace = :namespace "
                "AND table_name = :table"
            ),
            {"catalog": catalog.name, "namespace": namespace, "table": table},
        ).first()
    return CatalogPointer(namespace, table, row[0] if row else None, row[1] if row else None)


def track_catalog_move(session: Session, before: CatalogPointer, after: CatalogPointer) -> None:
    """Restore ``before`` if the session's current transaction does not commit."""

    if after.location == before.location:
        return
    transaction = session.get_nested_transaction() or session.get_transaction()
    if transaction is None:
        raise RuntimeError("an Iceberg commit requires an active database transaction")
    pending: dict[SessionTransaction, list[Move]] = session.info.setdefault(_PENDING_KEY, {})
    pending.setdefault(transaction, []).append((before, after))


@event.listens_for(Session, "after_commit")
def _mark_committed(session: Session) -> None:
    # Fires for a savepoint release as well as for the root commit.
    if not session.info.get(_PENDING_KEY):
        return
    transaction = session.get_nested_transaction() or session.get_transaction()
    if transaction is not None:
        session.info.setdefault(_COMMITTED_KEY, set()).add(transaction)


@event.listens_for(Session, "after_transaction_end")
def _settle_catalog_moves(session: Session, transaction: SessionTransaction) -> None:
    pending: dict[SessionTransaction, list[Move]] | None = session.info.get(_PENDING_KEY)
    if not pending:
        return
    moves = pending.pop(transaction, [])
    settled: set[SessionTransaction] = session.info.get(_COMMITTED_KEY, set())
    committed = transaction in settled
    settled.discard(transaction)
    if moves and committed and transaction.parent is not None:
        pending.setdefault(transaction.parent, []).extend(moves)
    elif moves and not committed:
        _restore_catalog_pointers(moves)
    if not pending:
        session.info.pop(_PENDING_KEY, None)
        session.info.pop(_COMMITTED_KEY, None)


def _restore_catalog_pointers(moves: list[Move]) -> None:
    """Point each table back where it was, unless someone has moved it since."""

    from backend.core.tables.iceberg import get_catalog

    try:
        catalog = get_catalog()
        with catalog.engine.begin() as connection:
            for before, after in reversed(moves):
                params = {
                    "catalog": catalog.name,
                    "namespace": after.namespace,
                    "table": after.table,
                    "after": after.location,
                    "location": before.location,
                    "previous": before.previous,
                }
                where = (
                    "WHERE catalog_name = :catalog AND table_namespace = :namespace "
                    "AND table_name = :table AND metadata_location = :after"
                )
                if before.location is None:
                    connection.execute(text(f"DELETE FROM iceberg_tables {where}"), params)
                    continue
                connection.execute(
                    text(
                        "UPDATE iceberg_tables SET metadata_location = :location, "
                        f"previous_metadata_location = :previous {where}"
                    ),
                    params,
                )
    except Exception:  # noqa: BLE001 - a rollback must stay usable if the catalog is down
        logger.exception(
            "Could not restore %d Iceberg catalog pointers after a rolled-back transaction: %s",
            len(moves),
            [(after.namespace, after.table, before.location) for before, after in moves],
        )


__all__ = ["CatalogPointer", "catalog_pointer", "track_catalog_move"]
