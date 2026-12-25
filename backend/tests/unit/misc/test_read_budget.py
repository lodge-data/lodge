"""Signed-in reads stop their database work when the gateway stops waiting."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

from backend.api.ontology import read_budget
from backend.core.db import statement_budget as budget_module
from backend.core.db.statement_budget import StatementBudgetExceeded

pytestmark = pytest.mark.unit


class _Canceled(Exception):
    pgcode = "57014"


class _Deadlock(Exception):
    pgcode = "40P01"


def test_the_route_runs_inside_a_budget_just_under_the_gateway() -> None:
    seen = {}

    @read_budget.gateway_read_budget
    def route(value: int) -> int:
        seen["budget"] = budget_module._current.get()
        return value * 2

    assert route(21) == 42
    assert seen["budget"] is not None
    assert seen["budget"].statement_ms == int(read_budget.READ_BUDGET_SECONDS * 1000)
    assert read_budget.READ_BUDGET_SECONDS < 60
    assert budget_module._current.get() is None


@pytest.mark.parametrize(
    "error",
    [
        StatementBudgetExceeded("spent"),
        OperationalError("SELECT 1", {}, _Canceled("canceling statement due to statement timeout")),
    ],
)
def test_a_read_out_of_budget_answers_a_retryable_503(error: Exception) -> None:
    @read_budget.gateway_read_budget
    def route() -> None:
        raise error

    with pytest.raises(HTTPException) as raised:
        route()

    assert raised.value.status_code == 503
    assert raised.value.headers == {"Retry-After": "5"}


def test_other_database_errors_propagate_unchanged() -> None:
    error = OperationalError("SELECT 1", {}, _Deadlock("deadlock detected"))

    @read_budget.gateway_read_budget
    def route() -> None:
        raise error

    with pytest.raises(OperationalError) as raised:
        route()

    assert raised.value is error


def test_a_tighter_outer_budget_is_kept() -> None:
    """A public app's stricter budget survives the handler's own."""

    seen = {}

    @read_budget.gateway_read_budget
    def route() -> None:
        seen["budget"] = budget_module._current.get()

    with budget_module.statement_budget(statement_ms=15_000, total_seconds=30.0):
        outer = budget_module._current.get()
        route()

    assert seen["budget"].statement_ms == 15_000
    assert seen["budget"].deadline == outer.deadline
