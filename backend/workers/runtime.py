"""Shared runtime helpers for Lodge worker actors."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import uuid
from collections.abc import Callable, Coroutine, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Optional, TypeVar

import backend.core.db.access_settings  # noqa: F401 -- installs identity stamping
from backend.config import settings
from backend.core.embeddings.tenant_routing import TenantRoutingEmbedder
from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.jobs.failure_codes import ERROR_CODE_KEY, failure_code
from backend.core.vectors.base import VectorStore
from backend.core.vectors.pgvector import PgVectorStore
from backend.models.connectors.ingestion_jobs import IngestionJob

logger = logging.getLogger(__name__)

_engine = None
_control_engine = None
_loop_local = threading.local()
_durable_loop_lock = threading.Lock()
_durable_loop: asyncio.AbstractEventLoop | None = None
_durable_loop_thread: threading.Thread | None = None
_durable_loop_pid: int | None = None

_ResultT = TypeVar("_ResultT")


def get_redis():
    from backend.core.clients.redis import get_redis as _get_redis

    return _get_redis()


def get_engine():
    from backend.workers.access_context import system_access_active

    if system_access_active():
        from backend.workers.system_database import get_system_engine

        return get_system_engine()
    global _engine
    if _engine is None:
        from sqlmodel import create_engine

        from backend.core.clients.pg_keepalives import PG_KEEPALIVE_CONNECT_ARGS

        sync_url = settings.database_url.replace("+asyncpg", "")
        # Process-local and deliberately bounded. Work above this concurrency
        # waits for a checkout instead of opening more PostgreSQL backends. The
        # service-level check in ``backend.workers.capacity`` accounts for this
        # pool plus heartbeat, progress, and thread-local vector pools before
        # Dramatiq starts consuming messages.
        _engine = create_engine(
            sync_url,
            pool_size=settings.worker_database_pool_size,
            max_overflow=settings.worker_database_max_overflow,
            # Self-healing (see app_database.py): stale pooled connections
            # reconnect instead of failing one checkout each - a mid-run
            # failure here can abort an in-flight resolution or extraction.
            pool_pre_ping=True,
            pool_recycle=300,
            pool_use_lifo=True,
            connect_args={**PG_KEEPALIVE_CONNECT_ARGS, "connect_timeout": 10},
        )
        if not settings.debug:
            from sqlalchemy import event

            event.listen(_engine, "connect", _check_runtime_role)
    return _engine


def _check_runtime_role(connection, record) -> None:
    from backend.core.db.role_validation import check_connection_role

    check_connection_role(connection, system=False)


def get_session():
    from sqlmodel import Session

    return Session(get_engine())


def get_control_engine():
    """Process-local pool behind ``get_control_session`` (see its docstring)."""
    global _control_engine
    if _control_engine is None:
        from sqlmodel import create_engine

        from backend.core.clients.pg_keepalives import PG_KEEPALIVE_CONNECT_ARGS

        _control_engine = create_engine(
            settings.database_url.replace("+asyncpg", ""),
            pool_size=settings.worker_control_pool_size,
            max_overflow=settings.worker_control_max_overflow,
            pool_timeout=10,
            pool_pre_ping=True,
            pool_recycle=300,
            pool_use_lifo=True,
            connect_args=PG_KEEPALIVE_CONNECT_ARGS,
        )
        if not settings.debug:
            from sqlalchemy import event

            event.listen(_control_engine, "connect", _check_runtime_role)
    return _control_engine


def get_control_session():
    from sqlmodel import Session

    return Session(get_control_engine())


def refresh_settings_overrides() -> None:
    """Apply DB-stored setting overrides (configured agent model + provider API
    keys, throughput knobs) before running an admin job in the worker.

    Without this the worker's ``settings`` lacks the admin-configured provider
    credentials, so ``get_active_agent`` judges the chosen model unavailable and
    silently falls back to a different provider than the operator selected.

    The rows are re-read only when the settings table changed since this
    process last read it: one ``max(updated_at)`` probe, at most every couple of
    seconds, so a busy worker does not reload every setting for every message.
    """

    try:
        from backend.core.settings.store import refresh_overrides_if_stale

        with get_session() as session:
            refresh_overrides_if_stale(session)
    except Exception:
        logger.debug("Failed to refresh settings overrides for worker job", exc_info=True)


@contextmanager
def interrupt_on_worker_shutdown() -> Iterator[None]:
    """Raise dramatiq's ``Shutdown`` in this thread if the worker stops inside the block.

    ``notify_shutdown`` on an actor opts in every message it runs. An actor
    serving both short work, which the worker's shutdown grace lets finish,
    and work that outlives the grace opts in per message here, around only
    the long work, so the short work keeps its grace and the long work gets
    an ``Interrupt`` to record instead of a silent SIGKILL.
    """
    import dramatiq
    from dramatiq.middleware import ShutdownNotifications

    notifications = next(
        (
            middleware
            for middleware in dramatiq.get_broker().middleware
            if isinstance(middleware, ShutdownNotifications)
        ),
        None,
    )
    if notifications is None:
        logger.warning("worker broker has no ShutdownNotifications; lease recovery is the fallback")
        yield
        return
    notifications.manager.add_notification()
    try:
        yield
    finally:
        notifications.manager.remove_notification()


def get_loop() -> asyncio.AbstractEventLoop:
    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None
    if running_loop is not None:
        _loop_local.loop = running_loop
        return running_loop

    loop = getattr(_loop_local, "loop", None)
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        _loop_local.loop = loop
    asyncio.set_event_loop(loop)
    return loop


def run_durable_coroutine(coroutine: Coroutine[Any, Any, _ResultT]) -> _ResultT:
    """Run durable worker work on one process-owned asyncio event loop.

    Dramatiq invokes sync actors from multiple threads. Thread-local loops are
    correct for thread-local ingestion pipelines, but durable research runs
    also use process-global async state (the run manager and its Redis client).
    Moving those objects between actor-thread loops eventually raises
    ``... is bound to a different event loop``. Submit every durable run to one
    long-lived loop instead, while allowing multiple goals to make concurrent
    async progress on that loop.
    """

    loop = _get_durable_loop()
    if threading.current_thread() is _durable_loop_thread:
        raise RuntimeError("Cannot synchronously wait on the durable worker event loop")
    return asyncio.run_coroutine_threadsafe(coroutine, loop).result()


def hand_over_chats(timeout: float = 30.0) -> None:
    """Cut off the chat turns on this process's durable loop, saved and queued again."""
    with _durable_loop_lock:
        loop = _durable_loop
        if loop is None or loop.is_closed() or _durable_loop_pid != os.getpid():
            return
    from backend.api.research.run_manager import run_manager

    asyncio.run_coroutine_threadsafe(run_manager.shutdown(), loop).result(timeout)


def _get_durable_loop() -> asyncio.AbstractEventLoop:
    global _durable_loop
    global _durable_loop_pid
    global _durable_loop_thread

    current_pid = os.getpid()
    with _durable_loop_lock:
        if (
            _durable_loop is not None
            and not _durable_loop.is_closed()
            and _durable_loop_thread is not None
            and _durable_loop_thread.is_alive()
            and _durable_loop_pid == current_pid
        ):
            return _durable_loop

        ready = threading.Event()
        started: dict[str, asyncio.AbstractEventLoop | BaseException] = {}

        def run_loop() -> None:
            try:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                _loop_local.loop = loop
                started["loop"] = loop
            except BaseException as exc:
                started["error"] = exc
                ready.set()
                return
            ready.set()
            loop.run_forever()

        thread = threading.Thread(
            target=run_loop,
            name="lodge-durable-worker-loop",
            daemon=True,
        )
        thread.start()
        if not ready.wait(timeout=10):
            raise RuntimeError("Durable worker event loop did not start")
        startup_error = started.get("error")
        if isinstance(startup_error, BaseException):
            raise RuntimeError("Durable worker event loop failed to start") from startup_error
        loop = started.get("loop")
        if not isinstance(loop, asyncio.AbstractEventLoop):
            raise RuntimeError("Durable worker event loop started without a loop")
        _durable_loop = loop
        _durable_loop_thread = thread
        _durable_loop_pid = current_pid
        return _durable_loop


def get_pipeline(session_factory: Callable[[], Any]) -> IngestionPipeline:
    from backend.workers.access_context import system_access_active

    loop = get_loop()
    system = system_access_active()
    pipeline = getattr(_loop_local, "pipeline", None)
    bound_loop = getattr(_loop_local, "pipeline_loop", None)
    if (
        pipeline is not None
        and bound_loop is loop
        and getattr(_loop_local, "pipeline_system", False) == system
    ):
        return pipeline

    # Loop-local singleton shared across every tenant's jobs. It resolves each
    # job's search model at call time, so one connected after this worker
    # started is used at once; until then documents wait pending_embedding.
    embedder = TenantRoutingEmbedder()
    vectors = get_vector_store()

    object_storage = None
    try:
        from backend.modules.object_storage.factory import get_object_storage

        object_storage = get_object_storage()
    except Exception:
        logger.warning(
            "Object-storage backend unavailable; file ingests will fail until "
            "source-blob persistence is restored.",
            exc_info=True,
        )

    pipeline = IngestionPipeline(
        embedder=embedder,
        vectors=vectors,
        session_factory=session_factory,
        object_storage=object_storage,
    )
    _loop_local.pipeline = pipeline
    _loop_local.pipeline_loop = loop
    _loop_local.pipeline_system = system
    return pipeline


def get_vector_store() -> PgVectorStore:
    """Return the current runtime thread's one loop-bound vector store."""

    from backend.workers.access_context import system_access_active

    loop = get_loop()
    system = system_access_active()
    if system and threading.current_thread() is _durable_loop_thread:
        raise RuntimeError("the shared durable goal loop accepts principal work only")
    vectors = getattr(_loop_local, "vectors", None)
    bound_loop = getattr(_loop_local, "vectors_loop", None)
    if (
        vectors is not None
        and bound_loop is loop
        and getattr(_loop_local, "vectors_system", False) == system
    ):
        return vectors

    if vectors is not None:
        vectors.terminate()

    if system:
        from backend.workers.system_vectors import create_system_vector_store

        vectors = create_system_vector_store()
    else:
        vectors = PgVectorStore(
            connection_string=settings.pgvector_connection_string,
            min_size=settings.worker_vector_pool_min_size,
            max_size=settings.worker_vector_pool_max_size,
        )
    _loop_local.vectors = vectors
    _loop_local.vectors_loop = loop
    _loop_local.vectors_system = system
    return vectors


def get_vector_collection(name: str, dimension: int) -> VectorStore:
    """Return a collection-pinned view over the worker's budgeted pool."""

    return get_vector_store().collection(name, dimension)


def update_job(
    job_id: uuid.UUID,
    *,
    session_factory: Callable[[], Any],
    failure: Optional[BaseException] = None,
    **kwargs,
) -> None:
    """Write ``kwargs`` onto the job row.

    A ``status="failed"`` write also sets ``result_details.error_code`` from
    ``failure`` (``None`` when there is no fixable cause) unless the caller
    set it, so every failed job carries its code and a code from an earlier
    attempt never outlives a later failure with a different cause.
    """
    if kwargs.get("status") == "failed":
        details = dict(kwargs.get("result_details") or {})
        details.setdefault(ERROR_CODE_KEY, failure_code(failure))
        kwargs["result_details"] = details
    with session_factory() as session:
        job = session.get(IngestionJob, job_id, with_for_update=True)
        if job is None:
            logger.error("Job %s not found", job_id)
            return
        if job.status == "cancelled":
            # The job was cancelled out from under this worker -- by an operator
            # or by the pipeline stale-job watchdog, which cancels a job whose
            # worker it judged dead and releases the dispatch lock. If that
            # worker was merely stuck (not dead) and finalises late, it must not
            # resurrect the row: writing complete/failed here would un-cancel it
            # and re-run pipeline advancement. Cancelled is terminal; drop the
            # late write. (Cancellation is set directly on the row, never here.)
            logger.warning(
                "Ignoring update to cancelled job %s (fields=%s); late or "
                "duplicate finalize after cancellation",
                job_id,
                sorted(kwargs),
            )
            return
        for key, value in kwargs.items():
            if (
                key == "result_details"
                and isinstance(value, dict)
                and isinstance(job.result_details, dict)
            ):
                setattr(job, key, {**job.result_details, **value})
            else:
                setattr(job, key, value)
        job.updated_at = datetime.now(timezone.utc)
        session.add(job)
        session.commit()


def job_result_details(
    job_id: uuid.UUID,
    *,
    session_factory: Callable[[], Any],
) -> dict:
    with session_factory() as session:
        job = session.get(IngestionJob, job_id)
        if job is None or not isinstance(job.result_details, dict):
            return {}
        return dict(job.result_details)


def job_progress_counts(
    job_id: uuid.UUID,
    *,
    session_factory: Callable[[], Any],
) -> dict[str, int]:
    with session_factory() as session:
        job = session.get(IngestionJob, job_id)
        if job is None:
            return {
                "total_files": 0,
                "processed_files": 0,
                "skipped_files": 0,
                "failed_files": 0,
                "current": 0,
                "total": 0,
            }
        total_files = int(job.total_files or 0)
        processed_files = int(job.processed_files or 0)
        skipped_files = int(job.skipped_files or 0)
        failed_files = int(job.failed_files or 0)
        current = processed_files + skipped_files + failed_files
        return {
            "total_files": total_files,
            "processed_files": processed_files,
            "skipped_files": skipped_files,
            "failed_files": failed_files,
            "current": current,
            "total": total_files,
        }


def load_staging(
    staging_key: str,
    *,
    redis_factory: Callable[[], Any] = get_redis,
) -> bytes:
    r = redis_factory()
    data = r.get(staging_key)
    if data is None:
        raise ValueError(f"Staging key {staging_key} not found or expired")
    r.delete(staging_key)
    return data
