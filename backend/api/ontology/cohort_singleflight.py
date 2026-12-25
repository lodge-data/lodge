"""Share caller-invariant read cache misses without holding waiting DB sessions."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from contextvars import Context, ContextVar
from dataclasses import dataclass
from functools import partial, wraps
from threading import BoundedSemaphore, Lock
from typing import Any, ParamSpec, TypeVar

import anyio.to_thread
from fastapi import HTTPException, Response

from backend.api.ontology import page_distributed_flight
from backend.api.ontology.entity_cohort_cache import respond_cohort, storable_cohort
from backend.api.ontology.read_budget import READ_BUDGET_SECONDS
from backend.api.ontology.read_cache import ReadCacheLookup
from backend.core.authz.memo import invalidate_project_authz
from backend.core.db.statement_budget import remaining_budget_seconds, statement_budget
from backend.modules.ontology.read_cache import store
from backend.modules.ontology.timeseries.summary_projection_wait import warming_error

P = ParamSpec("P")
R = TypeVar("R")
logger = logging.getLogger(__name__)
_WAIT_SECONDS = 10.0
_COHORT_WAITERS = BoundedSemaphore(256)
_PAGE_WAITERS = BoundedSemaphore(256)
_REMOTE_FLIGHTS = BoundedSemaphore(256)
_lock = Lock()
_flights: dict[tuple[str, str], Future[SharedResponse | None]] = {}


@dataclass(frozen=True)
class SharedResponse:
    identity: str
    fence: str
    body: bytes
    status_code: int
    headers: dict[str, str]
    surface: str
    disclosure: dict[str, Any]


_received: ContextVar[SharedResponse | None] = ContextVar("cohort_cache_shared", default=None)
_flight_loop: ContextVar[asyncio.AbstractEventLoop | None] = ContextVar(
    "read_flight_loop", default=None
)


class _WaitForFill(Exception):
    def __init__(self, future: Future[SharedResponse | None]) -> None:
        super().__init__("A matching cohort response is being computed.")
        self.future = future


def _finish_remote(
    key: tuple[str, str], future: Future[SharedResponse | None], error: Exception | None = None
) -> None:
    with _lock:
        current = _flights.get(key) is future
        if current:
            _flights.pop(key, None)
    if current and not future.done():
        if error is None:
            future.set_result(None)
        else:
            future.set_exception(error)


async def _watch_remote(
    key: tuple[str, str], lease_key: str, future: Future[SharedResponse | None]
) -> None:
    try:
        async with asyncio.timeout(_WAIT_SECONDS + 2):
            await page_distributed_flight.wait_until_released(lease_key)
    except page_distributed_flight.WaitUnavailable as error:
        _finish_remote(key, future, error)
    except asyncio.CancelledError:
        _finish_remote(key, future)
        raise
    except TimeoutError:
        _finish_remote(key, future)
    except Exception:
        logger.exception("Page fill wait failed")
        _finish_remote(key, future, page_distributed_flight.WaitUnavailable())
    else:
        _finish_remote(key, future)
    finally:
        _REMOTE_FLIGHTS.release()


def _page_busy() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail="This page is busy. Please try again.",
        headers={"Retry-After": "1"},
    )


def wait_for_coalesced_cohort(
    route: Callable[P, Coroutine[Any, Any, R]],
) -> Callable[P, Coroutine[Any, Any, R]]:
    """Wait without a worker thread, then re-enter the authorized route."""

    @wraps(route)
    async def waiting(*args: P.args, **kwargs: P.kwargs) -> R:
        deadline: float | None = None
        received: SharedResponse | None = None
        while True:
            token = _received.set(received)
            loop_token = _flight_loop.set(asyncio.get_running_loop())
            try:
                return await route(*args, **kwargs)
            except _WaitForFill as wait:
                if deadline is None:
                    deadline = time.monotonic() + _WAIT_SECONDS
                remaining = deadline - time.monotonic()
                budget = remaining_budget_seconds()
                if budget is not None:
                    remaining = min(remaining, budget)
                if remaining <= 0 or not _COHORT_WAITERS.acquire(blocking=False):
                    raise warming_error() from None
                try:
                    received = await asyncio.wait_for(
                        asyncio.shield(asyncio.wrap_future(wait.future)), timeout=remaining
                    )
                    # A grant may have changed while another read was in flight.
                    invalidate_project_authz()
                except (TimeoutError, page_distributed_flight.WaitUnavailable):
                    raise warming_error() from None
                finally:
                    _COHORT_WAITERS.release()
            finally:
                _received.reset(token)
                _flight_loop.reset(loop_token)

    return waiting


def wait_for_coalesced_page(route: Callable[P, R]) -> Callable[P, Coroutine[Any, Any, R]]:
    @wraps(route)
    async def waiting(*args: P.args, **kwargs: P.kwargs) -> R:
        deadline: float | None = None
        received: SharedResponse | None = None
        # The same budget spans all attempts and is inherited by worker threads.
        with statement_budget(
            statement_ms=int(READ_BUDGET_SECONDS * 1000), total_seconds=READ_BUDGET_SECONDS
        ):
            while True:
                token = _received.set(received)
                loop_token = _flight_loop.set(asyncio.get_running_loop())
                try:
                    return await anyio.to_thread.run_sync(partial(route, *args, **kwargs))
                except _WaitForFill as wait:
                    if deadline is None:
                        deadline = time.monotonic() + _WAIT_SECONDS
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not _PAGE_WAITERS.acquire(blocking=False):
                        raise _page_busy() from None
                    try:
                        # A timed-out or canceled waiter must not cancel the shared fill.
                        received = await asyncio.wait_for(
                            asyncio.shield(asyncio.wrap_future(wait.future)), timeout=remaining
                        )
                        # Re-resolve grants instead of reusing the pre-wait request memo.
                        invalidate_project_authz()
                    except (TimeoutError, page_distributed_flight.WaitUnavailable):
                        raise _page_busy() from None
                    finally:
                        _PAGE_WAITERS.release()
                finally:
                    _received.reset(token)
                    _flight_loop.reset(loop_token)

    return waiting


def serve_coalesced_cohort(
    lookup: ReadCacheLookup,
    *,
    record: Callable[[str, dict[str, Any]], None],
    compute: Callable[[], dict[str, Any]],
) -> Response | dict[str, Any]:
    """Share only a fresh cacheable response with a newly authorized matching read."""

    def produce() -> tuple[Response | dict[str, Any], tuple[str, dict[str, Any]] | None]:
        result = compute()
        return respond_cohort(lookup, result), storable_cohort(result)

    return serve_coalesced_read(
        lookup, record=record, produce=produce, distributed=True, retry_error=warming_error
    )


def serve_coalesced_read(
    lookup: ReadCacheLookup,
    *,
    record: Callable[[str, dict[str, Any]], None],
    produce: Callable[[], tuple[Response | dict[str, Any], tuple[str, dict[str, Any]] | None]],
    distributed: bool = False,
    retry_error: Callable[[], HTTPException] = _page_busy,
) -> Response | dict[str, Any]:
    """Share computed bytes only after every recipient repeats authorization and fencing."""
    if lookup.response is not None:
        record(lookup.hit_surface, lookup.hit_disclosure)
        return lookup.response
    shared = _received.get()
    if (
        shared is not None
        and lookup.cacheable
        and (shared.identity, shared.fence) == (lookup.identity, lookup.fence)
    ):
        record(shared.surface, shared.disclosure)
        return Response(content=shared.body, status_code=shared.status_code, headers=shared.headers)
    if not lookup.cacheable:
        return produce()[0]
    key = (lookup.identity, lookup.fence)
    with _lock:
        future = _flights.get(key)
        leader = future is None
        if future is None:
            future = Future()
            _flights[key] = future
    if not leader:
        raise _WaitForFill(future)
    try:
        loop = _flight_loop.get() if distributed else None
        lease = page_distributed_flight.claim(*key) if loop is not None else None
    except BaseException:
        with _lock:
            if _flights.get(key) is future:
                _flights.pop(key, None)
        future.set_result(None)
        raise
    if lease is not None and lease.token is None:
        if not _REMOTE_FLIGHTS.acquire(blocking=False):
            _finish_remote(key, future)
            raise retry_error()
        watcher = _watch_remote(key, lease.key, future)
        try:
            assert loop is not None
            # The watcher can outlive the request; it needs no caller data or shared bytes.
            Context().run(asyncio.run_coroutine_threadsafe, watcher, loop)
        except BaseException:
            watcher.close()
            _REMOTE_FLIGHTS.release()
            _finish_remote(key, future)
            raise
        raise _WaitForFill(future)
    release_lease = lease is not None
    try:
        if lease is not None and store.read_entry(lookup.identity, lookup.fence) is not None:
            # Another process may have stored the page between our lookup and lease claim.
            page_distributed_flight.release(lease)
            release_lease = False
            raise _WaitForFill(future)
        response, storable = produce()
        if lease is not None and isinstance(response, Response) and storable is not None:
            release_lease = not page_distributed_flight.release_after_response(response, lease)
        shared = (
            SharedResponse(
                lookup.identity,
                lookup.fence,
                bytes(response.body),
                response.status_code,
                dict(response.headers),
                *storable,
            )
            if isinstance(response, Response) and storable is not None
            else None
        )
        future.set_result(shared)
        return response
    finally:
        if release_lease and lease is not None:
            page_distributed_flight.release(lease)
        if not future.done():
            future.set_result(None)
        with _lock:
            if _flights.get(key) is future:
                _flights.pop(key, None)
