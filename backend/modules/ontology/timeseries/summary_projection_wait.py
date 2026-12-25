"""Bounded wait for the first build of a never-built summary projection.

A shape that has been built is served from durable last-complete state and never
reaches this module. A shape's very first read has nothing to serve: the read
registers it, the worker builds it, and this wait lets the request that
triggered the build receive the result instead of an error. Only when the build
does not finish inside the budget does the caller answer with the documented,
retryable ``summary_projection_warming`` response.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from threading import BoundedSemaphore, Lock
from typing import Any, Coroutine, ParamSpec, TypeVar
from weakref import ReferenceType, WeakKeyDictionary, ref

import anyio.to_thread
from fastapi import HTTPException

from backend.config import settings
from backend.core.authz.memo import invalidate_project_authz
from backend.core.db.session import get_session
from backend.core.db.statement_budget import remaining_budget_seconds
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.modules.ontology.timeseries.summary_projection_cache import has_servable_projection

logger = logging.getLogger(__name__)

P = ParamSpec("P")
R = TypeVar("R")

WARMING_CODE = "summary_projection_warming"
UNAVAILABLE_CODE = "summary_projection_unavailable"
RETRY_AFTER_SECONDS = 5
_POLL_SECONDS = 0.5
# Waiting requests hold no worker threads; brief Redis/DB probes remain bounded.
_WAITERS = BoundedSemaphore(64)
_PROBE_SLOTS = BoundedSemaphore(8)
_PROBE_GATES: WeakKeyDictionary[asyncio.AbstractEventLoop, ReferenceType[asyncio.Semaphore]] = (
    WeakKeyDictionary()
)
_PROBE_GATES_LOCK = Lock()
_SNAPSHOT_EVERY = 4


class SummaryProjectionCold(Exception):
    """A projection read found no current or last-complete projection to serve."""

    def __init__(self, context: Any) -> None:
        super().__init__("Summary projection is warming.")
        self.context = context


@dataclass(frozen=True)
class _ColdAttempt:
    context: Any
    tenant_id: uuid.UUID | None


async def wait_for_summary_projection(context: Any) -> bool:
    """Wait up to the configured budget for the shape's first projection.

    Returns True once a projection can be served. The wait reads Redis only (an
    existence check, never a decode) and holds no database connection or
    summary slot: callers invoke it after leaving both.
    """

    budget = float(settings.ontology_summary_cold_wait_seconds)
    remaining = remaining_budget_seconds()
    if remaining is not None:
        budget = min(budget, remaining)
    if budget <= 0 or not _WAITERS.acquire(blocking=False):
        return False
    try:
        deadline = time.monotonic() + budget
        polls = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            # Redis answers most polls. The Postgres snapshot is checked every
            # few polls on a session of its own (this runs after the request's
            # session is released), because a build whose Redis write was
            # skipped over the byte budget is visible only there.
            try:
                if await asyncio.wait_for(
                    _probe_async(context, polls % _SNAPSHOT_EVERY == 0),
                    timeout=remaining,
                ):
                    return True
            except TimeoutError:
                return False
            polls += 1
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            await asyncio.sleep(min(_POLL_SECONDS, remaining))
    finally:
        _WAITERS.release()


def _probe_gate() -> asyncio.Semaphore:
    """Queue probes fairly within each event loop without retaining closed loops."""
    loop = asyncio.get_running_loop()
    with _PROBE_GATES_LOCK:
        previous = _PROBE_GATES.get(loop)
        gate = previous() if previous is not None else None
        if gate is None:
            gate = asyncio.Semaphore(8)
            _PROBE_GATES[loop] = ref(gate)
        return gate


async def _probe_async(context: Any, check_snapshot: bool) -> bool:
    async with _probe_gate():
        return await anyio.to_thread.run_sync(
            _probe, context, check_snapshot, abandon_on_cancel=True
        )


def _probe(context: Any, check_snapshot: bool) -> bool:
    if not _PROBE_SLOTS.acquire(blocking=False):
        return False
    try:
        return has_servable_projection(context) or (check_snapshot and _snapshot_exists(context))
    finally:
        _PROBE_SLOTS.release()


def _snapshot_exists(context: Any) -> bool:
    try:
        with get_session() as session:
            return has_servable_projection(context, session)
    except Exception:  # a failed probe must not end the wait early or fail the read
        logger.warning("Summary snapshot probe failed", exc_info=True)
        return False


def wait_for_cold_summary_projection(
    route: Callable[P, R],
) -> Callable[P, Coroutine[Any, Any, R]]:
    """Route decorator: answer a never-built shape from the build it triggered.

    The first read of a shape registers it and queues its build, then raises
    ``SummaryProjectionCold`` out of the route (releasing the summary slot and
    the database session). The wait runs here, outside both, and the route is
    entered once more; only a build that outlasts the budget becomes the
    documented retryable 503. The route function keeps its own authorization
    body untouched.
    """

    @wraps(route)
    async def waiting(*args: P.args, **kwargs: P.kwargs) -> R:
        def attempt() -> R | _ColdAttempt:
            try:
                return route(*args, **kwargs)
            except SummaryProjectionCold as cold:
                # A project capability check may establish tenant scope in this
                # worker thread; ContextVar writes do not flow back to the task.
                return _ColdAttempt(cold.context, get_tenant_id())

        result = await anyio.to_thread.run_sync(attempt)
        if not isinstance(result, _ColdAttempt):
            return result
        with tenant_scope(result.tenant_id):
            if not await wait_for_summary_projection(result.context):
                raise warming_error() from None
            # Project membership may have changed while the projection was built.
            invalidate_project_authz()
            result = await anyio.to_thread.run_sync(attempt)
            if isinstance(result, _ColdAttempt):
                raise warming_error() from None
            return result

    return waiting


def warming_error() -> HTTPException:
    """The retryable cold-start response: 503, Retry-After, machine-readable code."""

    return HTTPException(
        status_code=503,
        detail={
            "code": WARMING_CODE,
            "message": "Summary projection is warming.",
            "retry_after_seconds": RETRY_AFTER_SECONDS,
        },
        headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
    )


def unavailable_error() -> HTTPException:
    """The shape can never be cached for this project (direct observations)."""

    return HTTPException(
        status_code=503,
        detail={"code": UNAVAILABLE_CODE, "message": "Summary projection is unavailable."},
    )


__all__ = [
    "RETRY_AFTER_SECONDS",
    "SummaryProjectionCold",
    "UNAVAILABLE_CODE",
    "WARMING_CODE",
    "unavailable_error",
    "wait_for_cold_summary_projection",
    "wait_for_summary_projection",
    "warming_error",
]
