"""Transaction-local bookkeeping for explicit project-branch markers."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session as OrmSession

_RECORDED_KEY = "branch_changes_recorded"
_BY_TRANSACTION_KEY = "branch_changes_recorded_by_transaction"
_COMMITTED_KEY = "branch_changes_committed"
_BranchChangeKey = tuple[str, uuid.UUID]


def _active_transaction(session: OrmSession) -> Any | None:
    get_nested = getattr(session, "get_nested_transaction", None)
    get_root = getattr(session, "get_transaction", None)
    nested = get_nested() if get_nested is not None else None
    if nested is not None:
        return nested
    return get_root() if get_root is not None else None


def remember_branch_change(
    session: OrmSession,
    resource_kind: str,
    resource_id: uuid.UUID,
) -> None:
    """Remember an explicit marker until its root transaction ends."""

    key = (resource_kind, resource_id)
    recorded: set[_BranchChangeKey] = session.info.setdefault(_RECORDED_KEY, set())
    recorded.add(key)
    transaction = _active_transaction(session)
    if transaction is None:
        return
    by_transaction: dict[Any, set[_BranchChangeKey]] = session.info.setdefault(
        _BY_TRANSACTION_KEY, {}
    )
    by_transaction.setdefault(transaction, set()).add(key)


def is_branch_change_recorded(
    session: OrmSession,
    resource_kind: str,
    resource_id: uuid.UUID,
) -> bool:
    """Return whether an explicit marker is active in this transaction chain."""

    key = (resource_kind, resource_id)
    transaction = _active_transaction(session)
    if transaction is None:
        return key in session.info.get(_RECORDED_KEY, ())
    by_transaction: dict[Any, set[_BranchChangeKey]] = session.info.get(_BY_TRANSACTION_KEY, {})
    while transaction is not None:
        if key in by_transaction.get(transaction, ()):
            return True
        transaction = transaction.parent
    return False


def _remove_rolled_back_keys(
    session: OrmSession,
    transaction: Any,
    keys: set[_BranchChangeKey],
) -> None:
    by_transaction: dict[Any, set[_BranchChangeKey]] = session.info.get(_BY_TRANSACTION_KEY, {})
    recorded: set[_BranchChangeKey] = session.info.get(_RECORDED_KEY, set())
    for key in keys:
        parent = transaction.parent
        while parent is not None:
            if key in by_transaction.get(parent, ()):
                break
            parent = parent.parent
        else:
            recorded.discard(key)


@event.listens_for(OrmSession, "after_commit")
def _remember_successful_branch_change_transaction(session: OrmSession) -> None:
    transaction = _active_transaction(session)
    if transaction is None or (not transaction.nested and transaction.parent is not None):
        return
    by_transaction: dict[Any, set[_BranchChangeKey]] = session.info.get(_BY_TRANSACTION_KEY, {})
    if transaction not in by_transaction:
        return
    committed: set[Any] = session.info.setdefault(_COMMITTED_KEY, set())
    committed.add(transaction)


@event.listens_for(OrmSession, "after_transaction_end")
def _finish_branch_change_transaction(session: OrmSession, transaction: Any) -> None:
    # SQLAlchemy creates non-nested child transactions around ORM flushes.
    # Markers belong to the enclosing root/savepoint, so those children have
    # no ledger ownership and must not trigger a full set rebuild.
    if not transaction.nested and transaction.parent is not None:
        return
    by_transaction: dict[Any, set[_BranchChangeKey]] = session.info.get(_BY_TRANSACTION_KEY, {})
    transaction_keys = by_transaction.pop(transaction, set())
    committed: set[Any] = session.info.get(_COMMITTED_KEY, set())
    was_committed = transaction in committed
    committed.discard(transaction)

    if transaction.nested:
        if was_committed and transaction.parent is not None:
            by_transaction.setdefault(transaction.parent, set()).update(transaction_keys)
        elif not was_committed:
            _remove_rolled_back_keys(session, transaction, transaction_keys)
    else:
        session.info.pop(_RECORDED_KEY, None)
        by_transaction.clear()

    if not by_transaction:
        session.info.pop(_BY_TRANSACTION_KEY, None)
    if not committed:
        session.info.pop(_COMMITTED_KEY, None)
    if not session.info.get(_RECORDED_KEY):
        session.info.pop(_RECORDED_KEY, None)


__all__ = ["is_branch_change_recorded", "remember_branch_change"]
