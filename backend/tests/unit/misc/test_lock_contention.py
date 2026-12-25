"""Lock contention is recognized through the wrappers SQLAlchemy puts around it."""

from __future__ import annotations

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from backend.core.db.lock_contention import (
    LockContended,
    is_lock_contention,
    is_transaction_abort,
)


class _ServerError(Exception):
    def __init__(self, pgcode: str) -> None:
        super().__init__(pgcode)
        self.pgcode = pgcode


@pytest.mark.parametrize("pgcode", ["55P03", "40P01", "40001"])
def test_lock_timeout_deadlock_and_serialization_are_contention(pgcode: str) -> None:
    assert is_lock_contention(OperationalError("SELECT 1", {}, _ServerError(pgcode)))


def test_contention_is_found_under_the_error_raised_from_it() -> None:
    try:
        try:
            raise OperationalError("UPDATE entities", {}, _ServerError("55P03"))
        except OperationalError as inner:
            raise RuntimeError("step failed") from inner
    except RuntimeError as outer:
        assert is_lock_contention(outer)


@pytest.mark.parametrize(
    "exc",
    [
        IntegrityError("INSERT", {}, _ServerError("23505")),
        OperationalError("SELECT 1", {}, _ServerError("57014")),
        RuntimeError("nothing to do with locks"),
    ],
)
def test_other_failures_are_not_contention(exc: Exception) -> None:
    assert not is_lock_contention(exc)


def _wrapped(error, kind):
    if kind == "direct":
        return error
    outer = RuntimeError("value-free failure")
    if kind == "cause":
        outer.__cause__ = error
    else:
        outer.__context__ = error
        outer.__suppress_context__ = True
    return outer


@pytest.mark.parametrize("code", ["40P01", "40001", "25P02"])
@pytest.mark.parametrize("kind", ["direct", "cause", "suppressed"])
def test_transaction_aborts_are_found_without_unwrapping_private_errors(code, kind):
    error = OperationalError("private statement", {"private": "value"}, _ServerError(code))
    outer = _wrapped(error, kind)
    assert is_transaction_abort(outer)
    if kind != "direct":
        assert str(outer) == "value-free failure"


@pytest.mark.parametrize("code", ["55P03", "42501", "23505", "57014"])
def test_node_local_and_permission_failures_are_not_transaction_aborts(code):
    error = OperationalError("SELECT 1", {}, _ServerError(code))
    assert not is_transaction_abort(_wrapped(error, "suppressed"))


def test_wrapped_lost_connection_requires_rollback_but_is_not_contention():
    error = OperationalError("SELECT 1", {}, _ServerError("08006"), connection_invalidated=True)
    outer = _wrapped(error, "suppressed")
    assert is_transaction_abort(outer)
    assert not is_lock_contention(outer)


def test_cyclic_error_context_is_bounded():
    first, second = RuntimeError("first"), RuntimeError("second")
    first.__cause__, second.__cause__ = second, first
    assert not is_transaction_abort(first)
    assert not is_lock_contention(first)


@pytest.mark.parametrize("state", ["42501", "23514", "57014"])
def test_new_refusal_is_not_retried_due_to_older_contention(state):
    try:
        try:
            raise OperationalError("SQL", {}, _ServerError("55P03"))
        except OperationalError:
            raise OperationalError("SQL", {}, _ServerError(state))
    except OperationalError as refused:
        assert not is_lock_contention(refused)


def test_a_lock_lodge_refused_to_wait_for_is_contention():
    assert is_lock_contention(LockContended("held elsewhere"))
    assert is_lock_contention(_wrapped(LockContended("held elsewhere"), "cause"))


def test_a_permission_refusal_after_a_refused_lock_is_not_retried():
    refused = PermissionError("not allowed")
    refused.__context__ = LockContended("held elsewhere")
    assert not is_lock_contention(refused)
