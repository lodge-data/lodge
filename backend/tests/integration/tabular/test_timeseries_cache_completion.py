"""Cache gaps cannot masquerade as complete materialization or replay entity writes."""

from contextlib import contextmanager
from datetime import timedelta

import pyarrow as pa
import pytest
from sqlmodel import select

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesCache,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.tabular_mapping.materialization.cache_repair import (
    CACHE_REPAIR_PARENT,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.modules.ontology.timeseries import cache_normalized, cache_write
from backend.modules.ontology.timeseries.cache_completion import (
    CACHE_COMPLETION,
    cache_completion_current,
    record_cache_completion,
)
from backend.modules.ontology.timeseries.cache_read import load_cached_series
from tests.integration.tabular.test_normalized_timeseries_cache import prepare

pytestmark = pytest.mark.integration


def parent_fixture(session, project, monkeypatch):
    table, source, coverage, mapping, ref = prepare(session, project, monkeypatch)
    parent = session.get(TabularOntologyMaterializationRun, coverage.materialization_run_id)
    parent.completed_at = utcnow() + timedelta(seconds=1)
    parent.row_count = 3
    parent.entity_count = 1
    mapping.status = "active"
    session.add_all([parent, mapping])
    session.commit()
    return table, source, mapping, ref, parent


def test_cache_only_refresh_uses_worker_and_does_not_rematerialize(
    db_session, project, monkeypatch
):
    from backend.modules.ontology.projection import runner
    from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
        defer_or_enqueue_graph_refresh,
    )
    from backend.modules.ontology.tabular_mapping.materialization.freshness import (
        project_active_mapping_materialization_freshness,
    )

    table, _, mapping, ref, parent = parent_fixture(db_session, project, monkeypatch)
    assert not cache_completion_current(mapping, parent)
    before = project_active_mapping_materialization_freshness(db_session, project=project)
    assert before["cache_incomplete_mappings"] == 1
    child = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        cache_repair_only=True,
    )
    db_session.commit()
    assert child.id != parent.id
    assert child.execution_options[CACHE_REPAIR_PARENT] == str(parent.id)

    def forbidden(*args, **kwargs):
        pytest.fail("Repairing cached reads must not replay entity writes or refresh the graph")

    monkeypatch.setattr(runner, "materialize_tabular_ontology_mapping", forbidden)
    terminal = MaterializationTerminalState()
    result = runner.run_tabular_mapping_projection(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        trigger_kind="manual",
        existing_run=child,
        phase_checkpoint=db_session.commit,
        deferred_terminal_state=terminal,
    )
    assert result.id == child.id
    assert terminal.require() == ("completed", None)
    assert (result.row_count, result.entity_count) == (3, 1)
    assert cache_completion_current(mapping, result)
    assert load_cached_series(db_session, refs=[ref])[ref.id].values == [3.0, 9.0]
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.graph_refresh_dependency._enqueue", forbidden
    )
    defer_or_enqueue_graph_refresh(db_session, child)
    assert parent.status == "completed"
    child.status = "completed"
    child.completed_at = utcnow() + timedelta(seconds=2)
    db_session.add(child)
    db_session.commit()
    recovered = []
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.property_index_recovery.recover_completed_property_index",
        lambda session, *, parent, actor_id: recovered.append(parent.id),
    )
    reused = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        cache_repair_only=False,
    )
    assert reused.id == child.id
    assert recovered == [parent.id]

    # A certificate records an earlier successful build, not the continued
    # existence of every cached reference. Explicit repair must run again.
    for row in db_session.exec(select(EntityTimeSeriesCache)).all():
        db_session.delete(row)
    db_session.commit()
    assert cache_completion_current(mapping, child)
    assert not load_cached_series(db_session, refs=[ref])
    repaired = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        cache_repair_only=True,
    )
    db_session.commit()
    assert repaired.id != child.id
    assert repaired.status == "queued"
    assert repaired.execution_options[CACHE_REPAIR_PARENT] == str(child.id)
    coalesced = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        cache_repair_only=True,
    )
    assert coalesced.id == repaired.id
    repair_terminal = MaterializationTerminalState()
    runner.run_tabular_mapping_projection(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        trigger_kind="manual",
        existing_run=repaired,
        phase_checkpoint=db_session.commit,
        deferred_terminal_state=repair_terminal,
    )
    assert repair_terminal.require() == ("completed", None)
    assert cache_completion_current(mapping, repaired)
    assert load_cached_series(db_session, refs=[ref])[ref.id].values == [3.0, 9.0]
    defer_or_enqueue_graph_refresh(db_session, repaired)


@pytest.mark.parametrize("change", ["source", "mapping", "scope"])
def test_cache_repair_refuses_changed_parent_inputs(db_session, project, monkeypatch, change):
    from backend.modules.ontology.tabular_mapping.materialization.cache_repair import (
        repair_materialization_cache,
    )

    table, _, mapping, _, parent = parent_fixture(db_session, project, monkeypatch)
    child = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        cache_repair_only=True,
    )
    if change == "source":
        table.live_transaction_id = None
    elif change == "mapping":
        mapping.updated_at = parent.completed_at + timedelta(seconds=1)
    else:
        child.project_id = None
    with pytest.raises(ValueError, match="(unchanged|parent inputs)"):
        repair_materialization_cache(
            db_session,
            run=child,
            mapping=mapping,
            datatable=table,
            phase_checkpoint=lambda: pytest.fail("Invalid repair must not commit"),
            progress_callback=None,
            terminal_state=MaterializationTerminalState(),
        )


def test_cache_gap_and_changed_source_cannot_receive_completion_proof(
    db_session, project, monkeypatch
):
    table, _, mapping, _, parent = parent_fixture(db_session, project, monkeypatch)
    with pytest.raises(ValueError, match="uncached"):
        record_cache_completion(
            db_session,
            mapping=mapping,
            run=parent,
            result=cache_write.CacheBuildResult(0, 0, 1, refs_checked=1),
        )
    assert CACHE_COMPLETION not in parent.execution_options
    result = cache_write.rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    table.live_transaction_id = None
    db_session.add(table)
    with pytest.raises(ValueError, match="input changed"):
        record_cache_completion(db_session, mapping=mapping, run=parent, result=result)
    assert CACHE_COMPLETION not in parent.execution_options


def test_unversioned_source_cannot_receive_completion_proof(db_session, project, monkeypatch):
    table, _, mapping, _, parent = parent_fixture(db_session, project, monkeypatch)
    table.live_transaction_id = parent.source_transaction_id = None
    with pytest.raises(ValueError, match="immutable source transaction"):
        record_cache_completion(
            db_session,
            mapping=mapping,
            run=parent,
            result=cache_write.CacheBuildResult(1, 4, 0, refs_checked=1),
        )
    assert CACHE_COMPLETION not in parent.execution_options


@pytest.mark.parametrize("empty_table", [True, False])
def test_empty_result_is_complete_and_does_not_rescan(
    db_session, project, monkeypatch, empty_table
):
    table, _, mapping, ref, parent = parent_fixture(db_session, project, monkeypatch)

    @contextmanager
    def mapped(*args, **kwargs):
        yield pa.table(
            {
                "playerid": pa.array([] if empty_table else [99], type=pa.int64()),
                "played_at": pa.array([] if empty_table else [None], type=pa.timestamp("us")),
                "points": pa.array([] if empty_table else [1.0], type=pa.float64()),
            }
        )

    monkeypatch.setattr(cache_normalized, "mapped_source", mapped)
    result = cache_write.rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    record_cache_completion(db_session, mapping=mapping, run=parent, result=result)
    db_session.commit()
    assert result.rows_written == result.refs_checked == 1
    assert cache_completion_current(mapping, parent)
    assert load_cached_series(db_session, refs=[ref])[ref.id].at(utcnow()) == (None, None)
    monkeypatch.setattr(
        cache_normalized, "mapped_source", lambda *a, **k: pytest.fail("Empty is a cached result")
    )
    again = cache_write.rebuild_cache_for_mapping(
        db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
    )
    assert again.refs_reused == again.refs_checked == 1
    assert len(db_session.exec(select(EntityTimeSeriesCache)).all()) == 1


def test_partial_cache_writer_cannot_publish_complete_result(db_session, project, monkeypatch):
    _, _, mapping, _, _ = parent_fixture(db_session, project, monkeypatch)
    monkeypatch.setattr(
        cache_write,
        "rebuild_cache_for_refs",
        lambda *a, **k: cache_write.CacheBuildResult(0, 0, 1),
    )
    with pytest.raises(ValueError, match="uncached"):
        cache_write.rebuild_cache_for_mapping(
            db_session, mapping_id=mapping.id, tenant_id=project.tenant_id, now=utcnow()
        )


def test_a_source_that_moves_during_the_run_completes_it_without_the_proof(
    db_session, project, monkeypatch
):
    """A feed committing faster than a run finished failed every run and kept none."""

    from types import SimpleNamespace

    from backend.modules.ontology.projection.materialization_baseline import (
        semantic_materialization_options,
    )
    from backend.modules.ontology.tabular_mapping.materialization import batching_finalization
    from backend.modules.ontology.timeseries.cache_completion import (
        CACHE_SUPERSEDED,
        CacheSourceSuperseded,
    )

    table, _, mapping, _ref, run = parent_fixture(db_session, project, monkeypatch)
    pinned = run.source_transaction_id
    semantics_before = semantic_materialization_options(run.execution_options)
    real_build = batching_finalization.rebuild_cache_for_mapping

    def build_then_commit_newer_source(*args, **kwargs):
        result = real_build(*args, **kwargs)
        table.live_transaction_id = None  # the feed commits during the run
        db_session.add(table)
        return result

    monkeypatch.setattr(
        batching_finalization, "rebuild_cache_for_mapping", build_then_commit_newer_source
    )
    writer = SimpleNamespace(
        validation=SimpleNamespace(aggregation="time_series"),
        session=db_session,
        mapping=mapping,
        run=run,
        tenant_id=project.tenant_id,
        phase_checkpoint=None,
        progress_callback=None,
        _time=lambda _name, operation: operation(),
    )

    batching_finalization.build_time_series_cache(writer)

    assert CACHE_COMPLETION not in run.execution_options
    superseded = run.execution_options[CACHE_SUPERSEDED]
    assert superseded["live_transaction_id"] is None
    assert run.source_transaction_id == pinned
    assert not cache_completion_current(mapping, run)
    # An observation, not an input: the run stays a valid incremental baseline.
    assert semantic_materialization_options(run.execution_options) == semantics_before
    # Every other caller still refuses the proof outright.
    with pytest.raises(CacheSourceSuperseded, match="input changed"):
        record_cache_completion(
            db_session,
            mapping=mapping,
            run=run,
            result=cache_write.CacheBuildResult(
                1, 3, 0, refs_checked=1, source_transaction_id=pinned
            ),
        )
