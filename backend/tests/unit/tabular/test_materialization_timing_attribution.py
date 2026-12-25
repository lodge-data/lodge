"""Hot-path timings must exclude consumers and include window lookups."""

import shutil
import uuid
from contextvars import ContextVar
from types import SimpleNamespace

import pytest

from backend.core.observability import sql_operation_counter as sql_counter
from backend.modules.ontology.tabular_mapping.materialization import progress
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionCache,
)
from backend.modules.ontology.tabular_mapping.materialization.native_selection import (
    native_latest_row_source,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings
from backend.tests.unit.tabular.test_time_series_shadow import _arrow_source


def test_native_read_timing_excludes_consumer_work(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(total=64 * 1024**3, used=0, free=64 * 1024**3),
    )
    timings = StageTimings()
    rows = [{"identity": str(index), "value": index} for index in range(260)]
    source = _arrow_source(rows, timings)
    selected = native_latest_row_source(source, identity_columns=["identity"], recency_column=None)
    assert selected is not None
    clock = [100.0]
    monkeypatch.setattr(progress, "perf_counter", lambda: clock[0])

    def read_probe() -> None:
        clock[0] += 2.0

    source._probe = read_probe
    try:
        observed = []
        for row in selected:
            observed.append(row)
            clock[0] += 100.0  # Consumer preparation and persistence.
        assert observed == rows
        assert timings["runtime.selected_rows_read_native"] == 6.0  # Native SELECT and two pages.
        assert timings.item_counts["runtime.selected_rows_read_native"] == len(rows)
    finally:
        selected.close()


def test_window_cache_records_actual_lookup_and_skips_cached_keys(monkeypatch) -> None:
    clock = [0.0]
    monkeypatch.setattr(sql_counter, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(
        sql_counter, "_COUNTER", ContextVar("test", default=sql_counter.SqlCounter())
    )
    timings = StageTimings()
    entity_id = uuid.uuid4()

    def partitions(_size):
        clock[0] += 2.0
        yield [(uuid.uuid4(), "row", entity_id, uuid.uuid4(), None)]

    session = SimpleNamespace(
        execute=lambda _statement: SimpleNamespace(partitions=partitions)
    )
    cache = ExistingContributionCache(
        session,
        datatable_id=uuid.uuid4(),
        entity_types={"item"},
        tenant_id=None,
        release_windows=True,
        stage_timings_sec=timings,
    )
    cache.prefetch(["row"])
    cache.prefetch(["row"])
    assert cache["row"].entity_id == entity_id
    stage = "existing_contribution_lookup.stream_and_index"
    assert timings.item_counts[stage] == 1
    assert timings.calls[stage] == 1
    assert timings.db_seconds[stage] == 2.0
    cache.release_window()
    cache.prefetch(["row"])
    assert timings.item_counts[stage] == 2
    assert timings.calls["existing_contribution_lookup.sql_open_cursor"] == 2
    assert timings.db_seconds[stage] == 4.0
