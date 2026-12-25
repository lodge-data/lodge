from types import SimpleNamespace

import pytest

from backend.config.workers import WorkerSettings
from backend.workers.capacity import (
    calculate_worker_connection_capacity,
    validate_worker_cli_concurrency,
    validate_worker_connection_budget,
)

pytestmark = pytest.mark.unit


def _settings(**overrides: int) -> SimpleNamespace:
    values = {
        "worker_processes": 2,
        "worker_threads": 4,
        "worker_database_pool_size": 4,
        "worker_system_database_pool_size": None,
        "worker_database_max_overflow": 2,
        "worker_vector_pool_max_size": 1,
        "worker_heartbeat_pool_size": 1,
        "worker_heartbeat_max_overflow": 1,
        "worker_progress_pool_size": 1,
        "worker_progress_max_overflow": 1,
        "worker_control_pool_size": 1,
        "worker_control_max_overflow": 1,
        "worker_database_connection_budget": 50,
        "materialization_value_insert_workers": 4,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_default_worker_capacity_is_bounded_below_budget() -> None:
    capacity = calculate_worker_connection_capacity(_settings())

    assert capacity.sql_per_process == 6
    assert capacity.vector_pool_owners_per_process == 5
    assert capacity.vector_per_process == 5
    assert capacity.control_per_process == 2
    assert capacity.principal_per_process == 6
    assert capacity.per_process == 23
    assert capacity.total == 46
    assert capacity.side_sql_per_process == 2
    assert capacity.side_sql_per_thread == 0
    assert capacity.value_insert_shards_per_run == 1
    assert capacity.bundle_side_write_threaded is False
    assert validate_worker_connection_budget(_settings()) == capacity


def test_system_pool_override_is_accounted_separately_from_principal_pool() -> None:
    capacity = calculate_worker_connection_capacity(_settings(worker_system_database_pool_size=8))
    assert capacity.sql_per_process == 10
    assert capacity.principal_per_process == 6
    assert capacity.total == 54
    with pytest.raises(RuntimeError, match="exceeds"):
        validate_worker_connection_budget(_settings(worker_system_database_pool_size=8))


def test_system_pool_retains_a_connection_for_nested_work() -> None:
    with pytest.raises(RuntimeError, match="system SQL capacity"):
        validate_worker_connection_budget(
            _settings(
                worker_threads=2, worker_system_database_pool_size=2, worker_database_max_overflow=0
            )
        )


def test_materialization_side_headroom_never_adds_to_the_budget() -> None:
    starved = calculate_worker_connection_capacity(
        _settings(worker_threads=1, worker_database_pool_size=1, worker_database_max_overflow=0)
    )

    assert starved.side_sql_per_process == 0
    assert starved.value_insert_shards_per_run == 1
    assert starved.bundle_side_write_threaded is False
    assert starved.per_process == 1 + 1 + 2 + 2 + 2 + 2
    assert (
        "side headroom per process sql=0, per thread=0 "
        "(value insert shards=1, bundle side write=inline)"
    ) in starved.summary()

    wide = calculate_worker_connection_capacity(
        _settings(worker_threads=1, worker_database_pool_size=8, worker_database_max_overflow=0)
    )

    assert wide.side_sql_per_process == 7
    assert wide.side_sql_per_thread == 7
    assert wide.value_insert_shards_per_run == 4
    assert wide.bundle_side_write_threaded is True
    assert wide.total == wide.processes * wide.per_process

    shared = calculate_worker_connection_capacity(
        _settings(worker_threads=2, worker_database_pool_size=8, worker_database_max_overflow=0)
    )

    assert shared.side_sql_per_thread == 3
    assert shared.value_insert_shards_per_run == 3


def test_worker_refuses_to_start_above_connection_budget() -> None:
    with pytest.raises(RuntimeError, match=r"2 processes .* = 46") as exc_info:
        validate_worker_connection_budget(_settings(worker_database_connection_budget=33))

    assert "LODGE_WORKER_DATABASE_CONNECTION_BUDGET=33" in str(exc_info.value)


def test_worker_accepts_capacity_exactly_at_budget() -> None:
    capacity = validate_worker_connection_budget(_settings(worker_database_connection_budget=46))

    assert capacity.total == 46


def test_worker_reserves_a_connection_for_nested_authorization():
    with pytest.raises(RuntimeError, match="nested tool authorization"):
        validate_worker_connection_budget(
            _settings(worker_database_pool_size=4, worker_database_max_overflow=0)
        )


def test_vector_pool_minimum_cannot_exceed_maximum() -> None:
    with pytest.raises(ValueError, match="worker_vector_pool_min_size"):
        WorkerSettings(
            worker_vector_pool_min_size=3,
            worker_vector_pool_max_size=2,
        )


def test_worker_broker_namespace_has_a_shared_production_default() -> None:
    assert WorkerSettings().worker_broker_namespace == "dramatiq"


@pytest.mark.parametrize("fence", ["has spaces", "queue:separator", "bad{slot}"])
def test_worker_rollout_fence_rejects_unsafe_values(fence: str) -> None:
    with pytest.raises(ValueError, match="worker_rollout_fence"):
        WorkerSettings(worker_rollout_fence=fence)


@pytest.mark.parametrize("namespace", ["", "has spaces", "queue:separator"])
def test_worker_broker_namespace_rejects_unsafe_values(namespace: str) -> None:
    with pytest.raises(ValueError, match="worker_broker_namespace"):
        WorkerSettings(worker_broker_namespace=namespace)


def test_worker_cli_must_match_budgeted_concurrency() -> None:
    validate_worker_cli_concurrency(
        _settings(),
        ["dramatiq", "backend.workers", "--processes", "2", "--threads=4"],
    )

    with pytest.raises(RuntimeError, match="CLI processes=4, threads=4"):
        validate_worker_cli_concurrency(
            _settings(),
            ["dramatiq", "backend.workers", "-p", "4", "-t", "4"],
        )


def test_direct_dramatiq_defaults_cannot_bypass_budget() -> None:
    with pytest.raises(RuntimeError, match="CLI processes=10, threads=8"):
        validate_worker_cli_concurrency(_settings(), ["dramatiq", "backend.workers"])


@pytest.mark.parametrize(
    "arguments, option",
    [
        (["--processes", "2", "--processes=9"], "--processes"),
        (["-p", "2", "--processes", "9"], "--processes"),
        (["-p2", "-p=9"], "--processes"),
        (["--threads=4", "-t", "99"], "--threads"),
        (["-t4", "-t=99"], "--threads"),
    ],
)
def test_duplicate_dramatiq_concurrency_flags_fail_closed(
    arguments: list[str],
    option: str,
) -> None:
    with pytest.raises(RuntimeError, match=rf"Duplicate Dramatiq option {option}"):
        validate_worker_cli_concurrency(
            _settings(),
            ["dramatiq", "backend.workers", *arguments],
        )


@pytest.mark.parametrize(
    "arguments, expected",
    [
        (["-p20", "--threads", "4"], "CLI processes=20, threads=4"),
        (["--processes", "2", "-t=99"], "CLI processes=2, threads=99"),
    ],
)
def test_compact_dramatiq_concurrency_flags_cannot_bypass_budget(
    arguments: list[str],
    expected: str,
) -> None:
    with pytest.raises(RuntimeError, match=expected):
        validate_worker_cli_concurrency(
            _settings(),
            ["dramatiq", "backend.workers", *arguments],
        )


@pytest.mark.parametrize(
    "worker_target",
    ["backend.workers:broker", "backend.workers.agent_goals"],
)
def test_module_qualified_worker_targets_still_validate_concurrency(
    worker_target: str,
) -> None:
    with pytest.raises(RuntimeError, match="CLI processes=9, threads=4"):
        validate_worker_cli_concurrency(
            _settings(),
            ["dramatiq", worker_target, "--processes", "9", "--threads", "4"],
        )
