"""The materialization completion boundary requires complete time-series reads."""

from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.materialization import batching_finalization
from backend.modules.ontology.timeseries.cache_write import CacheBuildResult


def test_partial_fast_reads_prevent_success_at_materialization_closeout(monkeypatch):
    events = []
    monkeypatch.setattr(
        batching_finalization,
        "rebuild_cache_for_mapping",
        lambda *args, **kwargs: CacheBuildResult(3, 6, 1, refs_checked=4),
    )
    writer = SimpleNamespace(
        session=None,
        tenant_id=None,
        mapping=SimpleNamespace(id="mapping"),
        run=None,
        validation=SimpleNamespace(aggregation="time_series"),
        phase_checkpoint=lambda: events.append("checkpoint"),
        _time=lambda stage, callback: callback(),
        finalize_time_series_refs=lambda: events.append("refs"),
        publish_time_series_coverage=lambda: events.append("coverage"),
        persist_stage_timings=lambda: events.append("completed"),
    )
    writer.build_time_series_cache = lambda: batching_finalization.build_time_series_cache(writer)
    with pytest.raises(ValueError, match="uncached"):
        batching_finalization.finalize_time_series_outputs(writer, failure_count=0)
    assert events == ["refs", "coverage", "checkpoint"]
