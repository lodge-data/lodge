from __future__ import annotations

import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_mapping_rows
from backend.core.observability.materialization_stage_collector import (
    MaterializationStageCollector,
)
from backend.core.observability.sql_operation_counter import (
    activate_sql_counter,
    record_raw_sql_elapsed,
    sql_counter_snapshot,
)
from backend.core.tables.storage.tiered_read import TieredRowStream
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    StageTimings,
    activate_stage_sql_counter,
    add_stage_timing,
    record_nested_stage_timings,
    record_stage_timing,
    stage_timings_payload,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.rss_sampler import (
    ProcessRssSampler,
)
from backend.workers.tabular_materialization import _log_pool_headroom_plan

pytestmark = pytest.mark.unit


def test_stage_timings_preserve_calls_cpu_items_and_nested_measurements() -> None:
    timings = StageTimings()
    add_stage_timing(
        timings,
        "time_series_property_refs.python_deduplicate",
        1.25,
        cpu_seconds=1.2,
        items=50_000,
        db_calls=2,
        db_seconds=0.5,
    )
    add_stage_timing(
        timings,
        "time_series_property_refs.python_deduplicate",
        0.75,
        cpu_seconds=0.7,
        items=25_000,
        db_calls=1,
        db_seconds=0.2,
    )
    nested = StageTimings()
    nested.record("identifier_claim_scope_locks", 3.0, cpu_seconds=0.25, items=4)
    record_nested_stage_timings(timings, "persist_row_inserts", nested)

    assert stage_timings_payload(timings) == {
        "seconds": {
            "persist_row_inserts.identifier_claim_scope_locks": 3.0,
            "time_series_property_refs.python_deduplicate": 2.0,
        },
        "cpu_seconds": {
            "persist_row_inserts.identifier_claim_scope_locks": 0.25,
            "time_series_property_refs.python_deduplicate": 1.9,
        },
        "thread_cpu_seconds": {},
        "calls": {
            "persist_row_inserts.identifier_claim_scope_locks": 1,
            "time_series_property_refs.python_deduplicate": 2,
        },
        "items": {
            "persist_row_inserts.identifier_claim_scope_locks": 4,
            "time_series_property_refs.python_deduplicate": 75_000,
        },
        "iteration_seconds": {
            "persist_row_inserts.identifier_claim_scope_locks": [3.0, 3.0, 3.0, 3.0],
            "time_series_property_refs.python_deduplicate": [1.25, 0.75, 1.25, 0.75],
        },
        "iteration_items": {
            "persist_row_inserts.identifier_claim_scope_locks": [4, 4, 4, 4],
            "time_series_property_refs.python_deduplicate": [
                50_000,
                25_000,
                50_000,
                25_000,
            ],
        },
        "rss_start_mb": {},
        "rss_end_mb": {},
        "rss_peak_mb": {},
        "db_calls": {"time_series_property_refs.python_deduplicate": 3},
        "db_seconds": {"time_series_property_refs.python_deduplicate": 0.7},
        "iteration_db_seconds": {
            "time_series_property_refs.python_deduplicate": [0.5, 0.2, 0.5, 0.2]
        },
        "source": {},
    }


def test_source_metrics_are_bounded_payload_fields() -> None:
    timings = StageTimings()
    timings.record_source_metric("file_count", 4)
    timings.record_source_metric("decode_rows", 100)
    timings.record_source_metric("decode_rows", 50)

    assert timings.payload()["source"] == {"decode_rows": 150.0, "file_count": 4.0}


def test_worker_pool_concurrency_plan_is_numeric_and_persistable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "backend.core.clients.pool_headroom.per_thread_pool_headroom", lambda _session: 3
    )
    monkeypatch.setattr(
        "backend.modules.ontology.property_values.bulk_writes.value_insert_shard_count",
        lambda _session, *, requested: min(requested, 2),
    )
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.inserts."
        "bundle_side_write_fits_pool",
        lambda _session: True,
    )
    monkeypatch.setattr("backend.config.settings.materialization_value_insert_workers", 4)

    plan = _log_pool_headroom_plan(MagicMock(), run_id=uuid.uuid4())

    assert plan == {
        "pool_spare_connections": 3,
        "value_insert_requested_shards": 4,
        "value_insert_selected_shards": 2,
        "bundle_side_write_threaded": 1,
    }


def test_stage_sample_persists_cpu_and_current_and_peak_rss() -> None:
    timings = StageTimings()
    activate_stage_sql_counter()
    started = start_stage()
    record_raw_sql_elapsed(0.25)

    record_stage_timing(timings, "measured", started)

    assert set(timings) == set(timings.calls) == set(timings.cpu_seconds)
    assert set(timings) == set(timings.thread_cpu_seconds)
    assert set(timings) == set(timings.rss_start_mb) == set(timings.rss_end_mb)
    assert set(timings) == set(timings.rss_peak_mb)
    assert timings.db_calls == {"measured": 1}
    assert timings.db_seconds == {"measured": 0.25}
    assert timings.rss_peak_mb["measured"] >= timings.rss_start_mb["measured"]


def test_rss_peak_window_does_not_leak_a_prior_run_spike() -> None:
    sampler = ProcessRssSampler()
    sampler.record(1.0, 900.0)
    sampler.record(2.0, 120.0)
    sampler.record(3.0, 140.0)

    assert sampler.peak_since(1.0, 100.0) == 900.0
    assert sampler.peak_since(2.0, 100.0) == 140.0


def test_sql_counter_is_context_isolated_between_concurrent_runs() -> None:
    def measure(calls: int) -> tuple[int, float] | None:
        activate_sql_counter()
        for _ in range(calls):
            record_raw_sql_elapsed(0.1)
        return sql_counter_snapshot()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(measure, (2, 5)))

    assert results == [(2, pytest.approx(0.2)), (5, pytest.approx(0.5))]


def test_core_handoff_can_retain_pre_core_sql_counter() -> None:
    activate_stage_sql_counter()
    record_raw_sql_elapsed(0.125)
    activate_stage_sql_counter(reset=False)

    assert sql_counter_snapshot() == (1, pytest.approx(0.125))


def test_local_application_name_does_not_leak_after_commit(engine: object) -> None:
    with Session(engine) as session:
        original = session.scalar(text("SELECT current_setting('application_name')"))
        session.execute(
            text("SELECT set_config('application_name', 'materialization:probe:stage', true)")
        )
        assert session.scalar(text("SELECT current_setting('application_name')")) == (
            "materialization:probe:stage"
        )
        session.commit()
        assert session.scalar(text("SELECT current_setting('application_name')")) == original

    with Session(engine) as reused:
        assert reused.scalar(text("SELECT current_setting('application_name')")) == original


def test_raw_copy_is_counted_once_alongside_sqlalchemy_calls(engine: object) -> None:
    timings = StageTimings()
    activate_stage_sql_counter()
    with Session(engine) as session:
        started = start_stage()
        session.execute(text("CREATE TEMP TABLE telemetry_copy_probe (value text)"))
        copy_insert_mapping_rows(
            session,
            table_name="telemetry_copy_probe",
            column_names=("value",),
            rows=({"value": "one"}, {"value": "two"}),
        )
        record_stage_timing(timings, "copy", started)
        session.rollback()

    assert timings.db_calls == {"copy": 2}
    assert 0 < timings.db_seconds["copy"] <= timings["copy"]


def test_local_application_name_does_not_leak_after_rollback(engine: object) -> None:
    with Session(engine) as session:
        original = session.scalar(text("SELECT current_setting('application_name')"))
        session.execute(
            text("SELECT set_config('application_name', 'materialization:rollback', true)")
        )
        session.rollback()
        assert session.scalar(text("SELECT current_setting('application_name')")) == original


def test_row_source_measures_full_narrow_and_position_reads() -> None:
    timings = StageTimings()
    stream = TieredRowStream(
        columns=["id"],
        source="test",
        row_count=2,
        iter_batches=lambda: iter([[{"id": 1}, {"id": 2}]]),
        iter_columns=lambda _columns: iter([[(1,), (2,)]]),
        take_rows=lambda positions: [{"id": position + 1} for position in positions],
    )
    source = RowSource.from_stream(
        stream,
        stage=lambda: "scan",
        progress_callback=None,
        suspend_progress=lambda: True,
        stage_timings=timings,
    )

    assert list(source) == [{"id": 1}, {"id": 2}]
    assert list(source.iter_columns(["id"])) == [(1,), (2,)]
    assert source.take_rows([1]) == [{"id": 2}]
    assert timings.calls["runtime.source_batch_read_and_python_decode"] == 2
    assert timings.item_counts["runtime.source_batch_read_and_python_decode"] == 4
    assert timings.calls["runtime.source_position_read_and_python_decode"] == 1
    assert timings.item_counts["runtime.source_position_read_and_python_decode"] == 1


def test_collector_exports_runtime_cost_progress_and_recent_terminal_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = MagicMock()
    connection.execution_options.return_value = connection
    run_result = MagicMock()
    run_result.mappings.return_value.yield_per.return_value = iter(
        [
            {
                "run": "run-id",
                "mapping": "mapping-id",
                "mapping_name": "players",
                "status": "completed",
                "trigger_kind": "event",
                "current_stage": "completed",
                "rows_processed": 100,
                "rows_total": 100,
                "work_units_done": 900,
                "work_units_total": 1_000,
                "dispatch_count": 2,
                "attempt_count": 3,
                "failed_row_count": 4,
                "failure_sample_count": 2,
                "terminal_error_count": 0,
                "created_at": 5.0,
                "started_at": 10.0,
                "last_dispatched_at": 6.0,
                "first_claimed_at": 7.0,
                "heartbeat_at": 15.0,
                "progress_at": 16.0,
                "lease_expires_at": 30.0,
                "dispatch_expires_at": 8.0,
                "deadline_at": 100.0,
                "updated_at": 20.0,
                "completed_at": 21.0,
                "active_stage_started_at": 17.0,
                "active_stage_heartbeat_at": 19.0,
                "seconds": {
                    "persist_row_inserts": 4.0,
                    "stale_cleanup.delete_relationship_outputs.current_bundles": 0.25,
                    "unknown_stage": 99.0,
                },
                "cpu_seconds": {"persist_row_inserts": 0.5},
                "thread_cpu_seconds": {"persist_row_inserts": 0.25},
                "calls": {"persist_row_inserts": 2},
                "items": {"persist_row_inserts": 100},
                "iteration_seconds": {"persist_row_inserts": [1.0, 1.0, 3.0, 3.0]},
                "iteration_items": {"persist_row_inserts": [40, 40, 60, 60]},
                "rss_start_mb": {"persist_row_inserts": 200.0},
                "rss_end_mb": {"persist_row_inserts": 205.0},
                "rss_peak_mb": {"persist_row_inserts": 210.0},
                "db_calls": {"persist_row_inserts": 7},
                "db_seconds": {"persist_row_inserts": 3.5},
                "iteration_db_seconds": {"persist_row_inserts": [0.5, 0.5, 3.0, 3.0]},
                "source": {
                    "decode_rows": 100.0,
                    "scratch_peak_bytes": 4096.0,
                    "customer_secret": 99.0,
                },
                "runtime_plan": {
                    "pool_spare_connections": 3,
                    "value_insert_selected_shards": 2,
                    "secret_capacity": 99,
                },
            }
        ]
    )
    connection.execute.return_value = run_result
    connection.execute.side_effect = [
        run_result,
        MagicMock(
            mappings=lambda: MagicMock(
                all=lambda: [
                    {
                        "table_kind": "keys",
                        "reaper_calls": 2,
                        "rows_reclaimed": 20,
                        "wall_seconds": 1.5,
                        "cpu_seconds": 0.1,
                        "errors": 0,
                        "rows_written": 100,
                        "backlog_estimate": 80,
                    }
                ]
            )
        ),
    ]
    connection_context = MagicMock()
    connection_context.__enter__.return_value = connection
    engine = SimpleNamespace(connect=lambda: connection_context)
    monkeypatch.setattr("backend.app_database.engine", engine)

    families = {family.name: family for family in MaterializationStageCollector().collect()}

    assert families["lodge_materialization_run_stage_seconds"].samples[0].value == 4.0
    assert set(families["lodge_materialization_run_stage_seconds"].samples[0].labels) == {
        "run",
        "mapping",
        "mapping_name",
        "trigger_kind",
        "stage",
    }
    assert any(
        sample.labels["stage"] == "stale_cleanup.delete_relationship_outputs.current_bundles"
        and sample.value == 0.25
        for sample in families["lodge_materialization_run_stage_seconds"].samples
    )
    assert all(
        sample.labels["stage"] != "unknown_stage"
        for sample in families["lodge_materialization_run_stage_seconds"].samples
    )
    assert (
        families["lodge_materialization_run_rows_processed"].samples[0].labels["current_stage"]
        == "completed"
    )
    assert families["lodge_materialization_run_stage_cpu_seconds"].samples[0].value == 0.5
    assert families["lodge_materialization_run_stage_thread_cpu_seconds"].samples[0].value == 0.25
    assert families["lodge_materialization_run_stage_calls"].samples[0].value == 2.0
    assert families["lodge_materialization_run_stage_items"].samples[0].value == 100.0
    assert {
        sample.labels["kind"]: sample.value
        for sample in families["lodge_materialization_run_stage_iteration_seconds"].samples
    } == {"first": 1.0, "min": 1.0, "max": 3.0, "last": 3.0}
    assert {
        sample.labels["kind"]: sample.value
        for sample in families["lodge_materialization_run_stage_iteration_db_seconds"].samples
    } == {"first": 0.5, "min": 0.5, "max": 3.0, "last": 3.0}
    assert {
        sample.labels["kind"]: sample.value
        for sample in families["lodge_materialization_run_stage_iteration_items"].samples
    } == {"first": 40.0, "min": 40.0, "max": 60.0, "last": 60.0}
    rss_samples = families["lodge_materialization_run_stage_rss_megabytes"].samples
    assert {sample.labels["kind"]: sample.value for sample in rss_samples} == {
        "start": 200.0,
        "end": 205.0,
        "peak": 210.0,
    }
    assert families["lodge_materialization_run_stage_db_calls"].samples[0].value == 7.0
    assert families["lodge_materialization_run_stage_db_seconds"].samples[0].value == 3.5
    source_samples = families["lodge_materialization_run_source"].samples
    assert {sample.labels["measurement"]: sample.value for sample in source_samples} == {
        "decode_rows": 100.0,
        "scratch_peak_bytes": 4096.0,
    }
    runtime_plan_samples = families["lodge_materialization_run_runtime_plan"].samples
    assert {sample.labels["measurement"]: sample.value for sample in runtime_plan_samples} == {
        "pool_spare_connections": 3.0,
        "value_insert_selected_shards": 2.0,
    }
    assert families["lodge_materialization_run_rows_processed"].samples[0].value == 100.0
    work_samples = families["lodge_materialization_run_work_units"].samples
    assert {sample.labels["kind"]: sample.value for sample in work_samples} == {
        "done": 900.0,
        "total": 1_000.0,
    }
    lifecycle_samples = families["lodge_materialization_run_lifecycle_count"].samples
    assert {sample.labels["kind"]: sample.value for sample in lifecycle_samples} == {
        "dispatches": 2.0,
        "attempts": 3.0,
    }
    assert families["lodge_materialization_run_status"].samples[0].value == 1
    assert families["lodge_materialization_run_status"].samples[0].labels["trigger_kind"] == "event"
    assert families["lodge_materialization_run_status"].samples[0].labels["status"] == "completed"
    failure_samples = families["lodge_materialization_run_failures"].samples
    assert {sample.labels["kind"]: sample.value for sample in failure_samples} == {
        "row_errors": 4.0,
        "failure_samples": 2.0,
        "terminal_error": 0.0,
    }
    scratch_samples = families["lodge_materialization_scratch"].samples
    assert {sample.labels["measurement"]: sample.value for sample in scratch_samples}[
        "backlog_estimate"
    ] == 80.0
    timestamp_samples = families["lodge_materialization_run_timestamp_seconds"].samples
    assert {sample.labels["kind"]: sample.value for sample in timestamp_samples} == {
        "created": 5.0,
        "started": 10.0,
        "dispatched": 6.0,
        "claimed": 7.0,
        "heartbeat": 15.0,
        "progress": 16.0,
        "lease_expires": 30.0,
        "dispatch_expires": 8.0,
        "deadline": 100.0,
        "updated": 20.0,
        "completed": 21.0,
        "active_stage_started": 17.0,
        "active_stage_heartbeat": 19.0,
    }
    query = str(connection.execute.call_args_list[0].args[0])
    assert "LIMIT 50" in query
    assert "ORDER BY completed_at DESC, id DESC" in query
    assert "interval '24 hours'" in query
    assert "execution_options ? 'stage_timings'" not in query
    connection.execution_options.assert_called_once_with(stream_results=True, max_row_buffer=128)


def test_collector_drops_partial_parent_cursor_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = defaultdict(
        lambda: None,
        run="run-id",
        mapping="mapping-id",
        mapping_name="players",
        status="running",
        current_stage="read_rows",
        rows_processed=1,
        rows_total=2,
    )

    class FailingRows:
        def __iter__(self):
            yield row
            raise RuntimeError("cursor disconnected")

    connection = MagicMock()
    connection.execution_options.return_value = connection
    result = MagicMock()
    result.mappings.return_value.yield_per.return_value = FailingRows()
    connection.execute.return_value = result
    context = MagicMock()
    context.__enter__.return_value = connection
    monkeypatch.setattr("backend.app_database.engine", SimpleNamespace(connect=lambda: context))

    families = list(MaterializationStageCollector().collect())

    assert all(not family.samples for family in families)
