"""Fail-closed database connection accounting for the Dramatiq service."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

DURABLE_VECTOR_POOL_OWNERS_PER_PROCESS = 1


class WorkerCapacitySettings(Protocol):
    worker_processes: int
    worker_threads: int
    worker_database_pool_size: int
    worker_system_database_pool_size: int | None
    worker_database_max_overflow: int
    worker_vector_pool_max_size: int
    worker_heartbeat_pool_size: int
    worker_heartbeat_max_overflow: int
    worker_progress_pool_size: int
    worker_progress_max_overflow: int
    worker_control_pool_size: int
    worker_control_max_overflow: int
    worker_database_connection_budget: int
    materialization_value_insert_workers: int


@dataclass(frozen=True)
class WorkerConnectionCapacity:
    """Maximum connections one worker service can open concurrently.

    This deliberately excludes API, scheduler, migration, and operator
    connections. Deployment capacity planning must reserve separate headroom
    for those consumers below PostgreSQL's useful resource limit.
    """

    processes: int
    threads_per_process: int
    sql_per_process: int
    principal_per_process: int
    heartbeat_per_process: int
    progress_per_process: int
    control_per_process: int
    vector_per_thread: int
    value_insert_workers: int

    @property
    def side_sql_per_process(self) -> int:
        """SQL pool connections left once every actor thread holds one.

        Materialization fans out beyond its own session only from this
        headroom (``backend.core.clients.pool_headroom``): the new-entity
        value insert shards and the threaded relationship bundle side
        write borrow from the same bounded pool, so they never add to the
        budget. With no headroom both run on the caller's session.
        """

        return max(0, self.sql_per_process - self.threads_per_process)

    @property
    def side_sql_per_thread(self) -> int:
        """Each actor thread's even share of the side headroom.

        Runs decide their fan-out independently, so every thread is limited
        to its share; concurrent runs cannot jointly oversubscribe the pool.
        """

        return self.side_sql_per_process // max(1, self.threads_per_process)

    @property
    def value_insert_shards_per_run(self) -> int:
        shards = min(max(1, self.value_insert_workers), self.side_sql_per_thread)
        return shards if shards >= 2 else 1

    @property
    def bundle_side_write_threaded(self) -> bool:
        return self.side_sql_per_thread >= 1

    @property
    def vector_pool_owners_per_process(self) -> int:
        return self.threads_per_process + DURABLE_VECTOR_POOL_OWNERS_PER_PROCESS

    @property
    def vector_per_process(self) -> int:
        return self.vector_pool_owners_per_process * self.vector_per_thread

    @property
    def per_process(self) -> int:
        return (
            self.sql_per_process
            + self.principal_per_process
            + self.heartbeat_per_process
            + self.progress_per_process
            + self.control_per_process
            + self.vector_per_process
        )

    @property
    def total(self) -> int:
        return self.processes * self.per_process

    def summary(self) -> str:
        return (
            f"{self.processes} processes * (sql={self.sql_per_process} + "
            f"principal={self.principal_per_process} + "
            f"heartbeat={self.heartbeat_per_process} + "
            f"progress={self.progress_per_process} + "
            f"control={self.control_per_process} + "
            f"({self.threads_per_process} actor threads + "
            f"{DURABLE_VECTOR_POOL_OWNERS_PER_PROCESS} durable thread) * "
            f"vector={self.vector_per_thread}) "
            f"= {self.total}; materialization side headroom per process "
            f"sql={self.side_sql_per_process}, per thread={self.side_sql_per_thread} "
            f"(value insert shards="
            f"{self.value_insert_shards_per_run}, bundle side write="
            f"{'threaded' if self.bundle_side_write_threaded else 'inline'})"
        )


def calculate_worker_connection_capacity(
    settings: WorkerCapacitySettings,
) -> WorkerConnectionCapacity:
    return WorkerConnectionCapacity(
        processes=settings.worker_processes,
        threads_per_process=settings.worker_threads,
        sql_per_process=(
            (
                getattr(settings, "worker_system_database_pool_size", None)
                or settings.worker_database_pool_size
            )
            + settings.worker_database_max_overflow
        ),
        principal_per_process=(
            settings.worker_database_pool_size + settings.worker_database_max_overflow
        ),
        heartbeat_per_process=(
            max(2, settings.worker_heartbeat_pool_size + settings.worker_heartbeat_max_overflow)
        ),
        progress_per_process=(
            max(2, settings.worker_progress_pool_size + settings.worker_progress_max_overflow)
        ),
        control_per_process=(
            settings.worker_control_pool_size + settings.worker_control_max_overflow
        ),
        vector_per_thread=settings.worker_vector_pool_max_size,
        value_insert_workers=settings.materialization_value_insert_workers,
    )


def validate_worker_cli_concurrency(
    settings: WorkerCapacitySettings,
    argv: Sequence[str],
) -> None:
    """Reject a Dramatiq CLI shape that bypasses the configured accounting.

    API and test processes import actor modules to enqueue messages, so this
    check activates only when ``backend.workers`` is the CLI broker module.
    """

    if not any(
        argument == "backend.workers"
        or argument.startswith("backend.workers:")
        or argument.startswith("backend.workers.")
        for argument in argv
    ):
        return
    processes = _dramatiq_option(argv, "--processes", "-p", default=10)
    threads = _dramatiq_option(argv, "--threads", "-t", default=8)
    configured = (settings.worker_processes, settings.worker_threads)
    if (processes, threads) != configured:
        raise RuntimeError(
            "Dramatiq CLI concurrency is outside the worker connection plan: "
            f"CLI processes={processes}, threads={threads}; configured "
            f"LODGE_WORKER_PROCESSES={configured[0]}, "
            f"LODGE_WORKER_THREADS={configured[1]}. Use the configured values so "
            "the database connection budget remains enforceable."
        )


def _dramatiq_option(
    argv: Sequence[str],
    long_name: str,
    short_name: str,
    *,
    default: int,
) -> int:
    found: list[tuple[str, str]] = []
    for index, argument in enumerate(argv):
        if argument in {long_name, short_name}:
            try:
                found.append((argument, argv[index + 1]))
            except IndexError as exc:
                raise RuntimeError(f"Invalid Dramatiq option {argument}") from exc
        prefix = f"{long_name}="
        if argument.startswith(prefix):
            found.append((long_name, argument.removeprefix(prefix)))
        elif argument.startswith(short_name) and argument != short_name:
            found.append((short_name, argument.removeprefix(short_name).removeprefix("=")))
    if len(found) > 1:
        flags = ", ".join(flag for flag, _value in found)
        raise RuntimeError(f"Duplicate Dramatiq option {long_name}: {flags}")
    if not found:
        return default
    argument, value = found[0]
    try:
        return int(value)
    except ValueError as exc:
        raise RuntimeError(f"Invalid Dramatiq option {argument}") from exc


def validate_worker_connection_budget(
    settings: WorkerCapacitySettings,
) -> WorkerConnectionCapacity:
    """Return the plan or refuse to start an over-budget worker service."""

    capacity = calculate_worker_connection_capacity(settings)
    if capacity.principal_per_process <= settings.worker_threads:
        raise RuntimeError(
            "Worker principal SQL capacity must exceed actor threads so retained run sessions "
            "leave a connection for nested tool authorization. Increase "
            "LODGE_WORKER_DATABASE_POOL_SIZE or LODGE_WORKER_DATABASE_MAX_OVERFLOW, "
            "or reduce worker threads within the verified database budget."
        )
    if capacity.sql_per_process <= settings.worker_threads:
        raise RuntimeError(
            "Worker system SQL capacity must exceed actor threads so nested system work "
            "can acquire a connection. Increase LODGE_WORKER_SYSTEM_DATABASE_POOL_SIZE "
            "or reduce worker threads within the verified database budget."
        )
    budget = settings.worker_database_connection_budget
    if capacity.total > budget:
        raise RuntimeError(
            "Worker database connection capacity exceeds "
            f"LODGE_WORKER_DATABASE_CONNECTION_BUDGET={budget}: "
            f"{capacity.summary()}. Lower worker processes, threads, or pool sizes; "
            "raise the budget only after verifying PostgreSQL capacity."
        )
    return capacity


__all__ = [
    "DURABLE_VECTOR_POOL_OWNERS_PER_PROCESS",
    "WorkerConnectionCapacity",
    "calculate_worker_connection_capacity",
    "validate_worker_cli_concurrency",
    "validate_worker_connection_budget",
]
