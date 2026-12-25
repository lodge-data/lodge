"""Recognize database errors that mean "another writer got there first"."""

from __future__ import annotations

from collections.abc import Iterator

#: Lock timeout, deadlock and serialization failure all require retrying after
#: the competing transaction finishes. The failed work must roll back first.
LOCK_CONTENTION_SQLSTATES = frozenset({"55P03", "40P01", "40001"})
_TRANSACTION_ABORT_SQLSTATES = frozenset({"40P01", "40001", "25P02"})


class LockContended(RuntimeError):
    """A lock Lodge needs is held elsewhere and Lodge chose not to wait for it.

    No SQLSTATE marks it (a ``pg_try_advisory_xact_lock`` that returned false, say).
    """


def error_chain(exc: BaseException) -> Iterator[BaseException]:
    """Yield an error and everything that caused it, once each, cycles included."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _sqlstate(exc: BaseException) -> str | None:
    original = getattr(exc, "orig", None) or exc
    code = getattr(original, "pgcode", None) or getattr(original, "sqlstate", None)
    return code if isinstance(code, str) else None


def is_lock_contention(exc: BaseException) -> bool:
    """Find the current database failure through value-free error wrappers.

    An aborted-transaction wrapper can hide the original contention. A later
    permission, integrity or cancellation failure must retain its own meaning.
    """
    for error in error_chain(exc):
        if isinstance(error, PermissionError):
            return False
        if isinstance(error, LockContended):
            return True
        state = _sqlstate(error)
        if state in LOCK_CONTENTION_SQLSTATES:
            return True
        if state is not None and state != "25P02":
            return False
    return False


def is_transaction_abort(exc: BaseException) -> bool:
    """Whether an error chain requires rollback before any further writes.

    Inspect suppressed contexts without replacing a value-free outer exception.
    A lock timeout can remain node-local after its savepoint rolls back.
    """
    return any(
        getattr(error, "connection_invalidated", False)
        or _sqlstate(error) in _TRANSACTION_ABORT_SQLSTATES
        for error in error_chain(exc)
    )


__all__ = [
    "LOCK_CONTENTION_SQLSTATES",
    "LockContended",
    "error_chain",
    "is_lock_contention",
    "is_transaction_abort",
]
