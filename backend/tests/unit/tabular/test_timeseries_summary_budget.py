"""The summary read stops once its answer can no longer be delivered."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

from backend.api.ontology.entity_summary_budget import (
    _SUMMARY_STATEMENT_BUDGET_MS,
    _is_statement_timeout,
    _summary_budget,
)


class _Orig(Exception):
    def __init__(self, pgcode: str | None) -> None:
        super().__init__("boom")
        self.pgcode = pgcode


def _operational(pgcode: str | None) -> OperationalError:
    return OperationalError("stmt", {}, _Orig(pgcode))


class _Session:
    """Records the statements the budget issues."""

    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, statement: object) -> None:
        self.statements.append(str(statement))


def test_budget_sits_under_the_gateway_timeout() -> None:
    # nginx abandons an /api/ request at 60s (proxy_read_timeout). A budget at
    # or above that would never fire before the gateway gave up, which is the
    # whole failure this exists to end.
    assert _SUMMARY_STATEMENT_BUDGET_MS < 60_000


def test_budget_is_applied_to_the_session() -> None:
    session = _Session()
    with _summary_budget(session):  # type: ignore[arg-type]
        pass
    assert len(session.statements) == 1
    assert "SET LOCAL statement_timeout" in session.statements[0]
    assert str(_SUMMARY_STATEMENT_BUDGET_MS) in session.statements[0]


def test_statement_timeout_is_matched_on_sqlstate_not_message() -> None:
    assert _is_statement_timeout(_operational("57014")) is True
    assert _is_statement_timeout(_operational("40P01")) is False
    assert _is_statement_timeout(_operational(None)) is False


def test_cancelled_summary_answers_503_with_retry_after() -> None:
    session = _Session()
    with pytest.raises(HTTPException) as caught:
        with _summary_budget(session):  # type: ignore[arg-type]
            raise _operational("57014")

    assert caught.value.status_code == 503
    assert caught.value.headers == {"Retry-After": "5"}
    assert "Narrow the cohort" in caught.value.detail


def test_an_unrelated_database_fault_still_propagates() -> None:
    """A deadlock is not a budget overrun. Translating every OperationalError
    into "too slow, narrow your cohort" would bury real faults behind advice
    that cannot fix them."""

    session = _Session()
    with pytest.raises(OperationalError):
        with _summary_budget(session):  # type: ignore[arg-type]
            raise _operational("40P01")
