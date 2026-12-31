"""What a person reads when the database refuses an access confirmation."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import DBAPIError

from backend.modules.permissions.data_access.rule_store import RuleError
from backend.modules.permissions.data_access.source_trust import request_in_savepoint


class _Refused(Exception):
    def __init__(self, state: str, message: str, constraint: str | None = None) -> None:
        super().__init__(message)
        self.sqlstate = state
        self.diag = SimpleNamespace(message_primary=message, constraint_name=constraint)


def _reason(error: Exception) -> str | None:
    def action() -> None:
        raise error

    session = MagicMock()
    reason = request_in_savepoint(session, action)
    session.begin_nested.return_value.rollback.assert_called_once_with()
    return reason


def _database(refusal: _Refused) -> DBAPIError:
    return DBAPIError("INSERT INTO access_secret_table VALUES (1)", {}, refusal)


@pytest.mark.parametrize("state", ["23514", "P0001"])
def test_a_message_lodge_raised_is_shown(state: str) -> None:
    text = "Choose an active mapping and its exact input revision"
    assert _reason(_database(_Refused(state, text))) == text


@pytest.mark.parametrize(
    "refusal",
    [
        _Refused("23514", "violates check constraint", "access_secret_check"),
        _Refused("23505", "duplicate key violates access_secret_table_pkey"),
        _Refused("55P03", "canceling statement: access_secret_table"),
    ],
)
def test_any_other_database_refusal_names_nothing_internal(refusal: _Refused) -> None:
    assert _reason(_database(refusal)) == "The change could not be saved. Try again."


def test_a_rule_error_is_shown_as_written() -> None:
    assert _reason(RuleError("This rule was removed.")) == "This rule was removed."
