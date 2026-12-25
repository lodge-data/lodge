"""Savepoint isolation for one pipeline node dispatch."""

from typing import Any

from sqlmodel import Session

import backend.modules.managed_pipelines.runs.node_dispatch as _node_dispatch


def _dispatch_isolated(session: Session, **kwargs: Any) -> None:
    """Dispatch one node inside its own savepoint.

    A database error in one node (a constraint violation, say) would otherwise
    leave the shared session unusable, and every later node of the same advance
    would then fail with an unrelated PendingRollbackError. Rolling back only
    the node's savepoint keeps the session usable, so the failure is recorded
    on that node alone. A dispatcher that commits closes the savepoint; a
    later error must roll back its replacement transaction before failure writes.
    """

    savepoint = session.begin_nested()
    try:
        _node_dispatch._dispatch_ready_node(session, **kwargs)
    except BaseException:
        # A failed flush deactivates the savepoint without ending it, so test
        # whether it is still open, not is_active. A dispatcher can leave its
        # own savepoint open above this one when it raises (the mapping step
        # does); rolling this one back closes that too.
        if _still_open(session, savepoint):
            savepoint.rollback()
        else:
            # A dispatcher's commit closed our savepoint. Roll back its
            # replacement transaction before the caller records any failure.
            session.rollback()
        raise
    if session.get_nested_transaction() is savepoint:
        savepoint.commit()


def _still_open(session: Session, savepoint: Any) -> bool:
    nested = session.get_nested_transaction()
    while nested is not None:
        if nested is savepoint:
            return True
        nested = nested.parent
    return False
