"""Which Postgres failures a transform's author gets to read."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.core.transforms.sql.validation import _MSG_EXEC_FAILED, _postgres_failure_message

pytestmark = pytest.mark.unit


def _failure(pgcode: str | None, message: str) -> Exception:
    error = RuntimeError("wrapper with the full statement")
    error.orig = SimpleNamespace(pgcode=pgcode, diag=SimpleNamespace(message_primary=message))
    return error


def test_a_mistake_in_the_sql_is_named() -> None:
    reason = 'relation "data_1a2b3c4d_orders" does not exist'
    assert _postgres_failure_message(_failure("42P01", reason)).endswith(reason)


@pytest.mark.parametrize("pgcode", ["22P02", "42501", "53200", None])
def test_failures_that_can_carry_data_or_server_state_stay_generic(pgcode: str | None) -> None:
    # 22P02 quotes the row value that failed to convert.
    failure = _failure(pgcode, 'invalid input syntax for type integer: "secret"')
    assert _postgres_failure_message(failure) == _MSG_EXEC_FAILED


def test_other_exceptions_stay_generic() -> None:
    assert _postgres_failure_message(ValueError("internal path")) == _MSG_EXEC_FAILED
