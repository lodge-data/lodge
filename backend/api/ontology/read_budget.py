"""Stop a signed-in read's database work once its answer can no longer be delivered.

The gateway abandons an ``/api/`` request after 60 s (``nginx/app-server.conf``,
``proxy_read_timeout``), but a synchronous handler keeps running after the
client is gone, and signed-in requests carry no ``statement_timeout``. A read
that timed out at the gateway, retried on each replica, could keep statements
running long after anyone could receive the answer, holding locks a deploy
needed and reading the disk the whole time.

``gateway_read_budget`` bounds every statement of the route, and all of them
together, to just under the gateway's deadline, and answers a read that runs
out with a retryable 503 instead of an undeliverable result.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import wraps
from typing import Any, ParamSpec, TypeVar

from sqlalchemy.exc import OperationalError

from backend.core.db.statement_budget import (
    StatementBudgetExceeded,
    is_statement_timeout,
    statement_budget,
)
from backend.core.middleware.gateway_db_budget import (
    DEFAULT_DB_BUDGET_SECONDS,
    out_of_budget_error,
)

P = ParamSpec("P")
R = TypeVar("R")

#: Just under the gateway's 60 s, so the database stops when the caller has.
READ_BUDGET_SECONDS = DEFAULT_DB_BUDGET_SECONDS


def gateway_read_budget(route: Callable[P, R]) -> Callable[P, R]:
    """Route decorator: bound the route's database work to ``READ_BUDGET_SECONDS``."""

    @contextmanager
    def budget() -> Iterator[None]:
        try:
            with statement_budget(
                statement_ms=int(READ_BUDGET_SECONDS * 1000), total_seconds=READ_BUDGET_SECONDS
            ):
                yield
        except StatementBudgetExceeded:
            raise out_of_budget_error() from None
        except OperationalError as exc:
            if not is_statement_timeout(exc):
                raise
            raise out_of_budget_error() from exc

    if inspect.iscoroutinefunction(route):

        @wraps(route)
        async def async_bounded(*args: P.args, **kwargs: P.kwargs) -> Any:
            with budget():
                return await route(*args, **kwargs)  # type: ignore[misc]

        return async_bounded  # type: ignore[return-value]

    @wraps(route)
    def bounded(*args: P.args, **kwargs: P.kwargs) -> R:
        with budget():
            return route(*args, **kwargs)

    return bounded


__all__ = ["READ_BUDGET_SECONDS", "gateway_read_budget"]
