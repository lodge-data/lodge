"""Compensate object-storage writes when their database transaction rolls back."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from contextvars import Context, copy_context
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sqlalchemy import event
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import SessionTransaction
from sqlmodel import Session

from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.object_storage.cleanup import delete_written_keys

_PENDING_KEY = "lodge_pending_object_storage_writes_by_transaction"
_COMMITTED_KEY = "lodge_committed_object_storage_transactions"
logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from backend.modules.object_storage.transaction_allocations import ObjectAllocation


def track_transaction_writes(
    session: Session,
    keys: Iterable[str],
    *,
    allocation: ObjectAllocation | None = None,
) -> None:
    """Bind newly written blob keys to the session's current transaction."""

    transaction = session.get_nested_transaction() or session.get_transaction()
    if transaction is None:
        raise RuntimeError("object-storage writes require an active database transaction")
    fresh_keys = frozenset(key for key in keys if key)
    if allocation is not None:
        allocation.register(sorted(fresh_keys))
    pending = _pending_by_transaction(session.info)
    pending.setdefault(transaction, []).append(
        WrittenObjects(get_object_storage(), copy_context(), fresh_keys)
    )


@dataclass(frozen=True)
class WrittenObjects:
    storage: ObjectStorageBackend
    storage_scope: Context
    keys: frozenset[str]


def _pending_by_transaction(
    info: dict[str, Any],
) -> dict[SessionTransaction, list[WrittenObjects]]:
    return info.setdefault(_PENDING_KEY, {})


@event.listens_for(OrmSession, "after_commit")
def _mark_transaction_committed(session: OrmSession) -> None:
    if not session.info.get(_PENDING_KEY):
        return
    transaction = session.get_nested_transaction() or session.get_transaction()
    if transaction is not None:
        committed: set[SessionTransaction] = session.info.setdefault(_COMMITTED_KEY, set())
        committed.add(transaction)


@event.listens_for(OrmSession, "after_transaction_end")
def _finish_transaction_writes(
    session: OrmSession,
    transaction: SessionTransaction,
) -> None:
    pending = session.info.get(_PENDING_KEY)
    if not pending:
        return
    writes = pending.pop(transaction, [])
    committed: set[SessionTransaction] = session.info.get(_COMMITTED_KEY, set())
    was_committed = transaction in committed
    committed.discard(transaction)

    if writes and was_committed and transaction.parent is not None:
        pending.setdefault(transaction.parent, []).extend(writes)
    elif writes and not was_committed:
        for write in reversed(writes):
            try:
                # Tenant and verified tenantless-project storage scopes may
                # already have exited when the database finally rolls back.
                write.storage_scope.run(delete_written_keys, write.storage, sorted(write.keys))
            except Exception:  # noqa: BLE001 - rollback must remain usable during storage failure
                logger.exception(
                    "Could not compensate %d rolled-back object-storage writes",
                    len(write.keys),
                )

    if not pending:
        session.info.pop(_PENDING_KEY, None)
        session.info.pop(_COMMITTED_KEY, None)


__all__ = ["track_transaction_writes"]
