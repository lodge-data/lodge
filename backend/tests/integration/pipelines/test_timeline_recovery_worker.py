"""Source recovery executes through the real leased worker without replaying outputs."""
# ruff: noqa: F811

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.runtime import Claimed, claim_run, fail_run
from backend.models.tables.entity_timeseries_cache import EntityTimeSeriesSourceCache
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun as Run
from backend.modules.ontology.projection.async_runs import RUN_KIND
from backend.modules.ontology.tabular_mapping.timeline_recovery_plan import (
    enqueue_timeline_recovery,
    resume_timeline_recovery,
)
from backend.tests.integration.pipelines.test_bounded_recovery_worker import outputs
from backend.tests.integration.ontology.test_certified_identity_delta import _row, native_case  # noqa: F401
from backend.tests.integration.tabular.test_materialization_progress_lock_through_completion import (
    committed_project,  # noqa: F401
)
from backend.tests.unit.pipelines.test_recovery_timeline_shadows import shared_worker_budget
from backend.tests.unit.tabular.test_tabular_property_index_runs import _Lease
from backend.workers.tabular_materialization import execute_materialization_run

pytestmark = pytest.mark.integration


@pytest.fixture
def db_session(committed_project):
    return committed_project[0]


@pytest.fixture
def project(committed_project):
    return committed_project[1]


@pytest.fixture
def session_factory(engine):
    # Progress and main work must commit independently, as they do in production.
    return lambda: Session(engine)


def _add_legacy_cache(session, mapping):
    from backend.models.tables.tabular_ontology import (
        EntityTimeSeriesCache,
        EntityTimeSeriesPropertyRef,
    )
    from backend.models.tables.tabular_timeseries_sources import (
        EntityTimeSeriesPropertyDefinition,
        EntityTimeSeriesSourceRef,
        EntityTimeSeriesSourceRefCoverage,
    )
    from backend.modules.ontology.timeseries.source_refs import source_property_view

    coverage = session.exec(
        select(EntityTimeSeriesSourceRefCoverage).where(
            EntityTimeSeriesSourceRefCoverage.mapping_id == mapping.id
        )
    ).one()
    definition = session.exec(
        select(EntityTimeSeriesPropertyDefinition).where(
            EntityTimeSeriesPropertyDefinition.mapping_id == mapping.id
        )
    ).one()
    for source in session.exec(
        select(EntityTimeSeriesSourceRef).where(EntityTimeSeriesSourceRef.mapping_id == mapping.id)
    ).all():
        virtual = source_property_view(source, definition, coverage.materialization_run_id)
        session.add(EntityTimeSeriesPropertyRef(**virtual.model_dump()))
        session.flush()
        normalized = session.get(EntityTimeSeriesCache, virtual.id)
        session.add(
            EntityTimeSeriesCache(
                **{
                    **normalized.model_dump(),
                    "id": uuid.uuid4(),
                    "ref_id": virtual.id,
                    "source_ref_id": None,
                    "definition_fingerprint": None,
                }
            )
        )
    session.commit()


@pytest.mark.parametrize("native_case", ["time_series"], indirect=True)
@pytest.mark.parametrize(
    "interrupt,stale,source_failure",
    [
        (False, False, False),
        (True, False, False),
        ("revision", False, False),
        ("cache", False, False),
        ("own_cache", False, False),
        ("deadline", False, False),
        (False, True, False),
        (False, False, True),
    ],
)
def test_actual_source_recovery_preserves_outputs_and_fills_only_missing_matrix(
    db_session,
    session_factory,
    project,
    monkeypatch,
    native_case,
    interrupt,
    stale,
    source_failure,
):
    commit, materialize, mapping, table = native_case
    commit("snapshot", [_row("r1", "A"), _row("r2", "A"), _row("r3", "B")])
    materialize(force=True, checkpoint=db_session.commit)
    db_session.commit()
    _add_legacy_cache(db_session, mapping)
    matrices = db_session.exec(
        select(EntityTimeSeriesSourceCache).where(
            EntityTimeSeriesSourceCache.mapping_id == mapping.id
        )
    ).all()
    assert len(matrices) == 2
    db_session.delete(matrices[0])
    if stale:
        matrices[1].updated_at -= timedelta(days=365)
        db_session.add(matrices[1])
    prior = Run(
        mapping_id=mapping.id,
        datatable_id=table.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_transaction_id=table.live_transaction_id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="cancelled",
        error="interrupted before cache completion",
    )
    db_session.add(prior)
    db_session.commit()
    before = outputs(db_session, mapping.id)
    run = enqueue_timeline_recovery(
        db_session,
        mapping=mapping,
        table=table,
        max_entities=2,
        max_matrices=1,
        max_cells=10,
        max_index_changes=100,
    )
    db_session.commit()

    def forbidden(*args, **kwargs):
        raise AssertionError("Source recovery must not replay materialization or rebuild arrays")

    monkeypatch.setattr(
        "backend.modules.ontology.projection.runner.materialize_tabular_ontology_mapping", forbidden
    )
    monkeypatch.setattr(
        "backend.modules.ontology.timeseries.cache_normalized.mapped_source", forbidden
    )
    monkeypatch.setattr("backend.workers.runtime.get_session", session_factory)
    monkeypatch.setattr("backend.core.runtime.sessions.progress_session", session_factory)
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.property_index_runs.dispatch_property_index_run",
        lambda *a, **k: None,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_shadows.materialization_resource_budget",
        shared_worker_budget,
    )
    claimed = claim_run(db_session, RUN_KIND, run.id)
    assert isinstance(claimed, Claimed)
    db_session.commit()
    from backend.modules.metering.request_lease import current_lease
    from backend.modules.ontology.tabular_mapping import timeline_recovery_worker as worker

    collect = worker.collect_timeline_shadows
    source_leases = []

    def collect_with_lease(*args, **kwargs):
        lease = current_lease()
        assert lease is not None
        source_leases.append(lease)
        if source_failure:
            raise ValueError("Injected source verification failure")
        return collect(*args, **kwargs)

    monkeypatch.setattr(worker, "collect_timeline_shadows", collect_with_lease)
    revision = worker.timeline_output_revisions
    calls = 0

    def stop_before_publication(*args, **kwargs):
        nonlocal calls
        calls += 1
        assert kwargs["cache_fence"].sealed and kwargs["cache_fence"].verified
        assert all(
            kwargs["cache_fence"].counts(b["source_id"])["legacy"] for b in kwargs["bindings"]
        )
        if interrupt and interrupt not in {"cache", "deadline", "own_cache"} and calls == 1:
            if interrupt == "revision":
                with session_factory() as concurrent:
                    concurrent.execute(
                        text("UPDATE entities SET updated_at=updated_at WHERE id=:id"),
                        {"id": kwargs["bindings"][0]["entity_id"]},
                    )
                    concurrent.commit()
            else:
                raise ValueError("Injected interruption after committed repairs")
        return revision(*args, **kwargs)

    monkeypatch.setattr(worker, "timeline_output_revisions", stop_before_publication)

    cache_verify = worker.TimelineCacheFence.verify
    cache_calls = 0

    def stop_during_cache_fence(proof, session, *, mapping, progress_callback):
        nonlocal cache_calls
        cache_calls += 1
        if cache_calls == 1 and interrupt == "cache":

            def interrupted(*_):
                raise ValueError("Injected interruption during cache fence")

            return cache_verify(proof, session, mapping=mapping, progress_callback=interrupted)
        if cache_calls == 2 and interrupt == "own_cache":
            session.execute(
                text(
                    "UPDATE entity_timeseries_cache SET updated_at=updated_at WHERE mapping_id=:id"
                ),
                {"id": mapping.id},
            )
        if cache_calls == 1 and interrupt == "deadline":
            clock = worker.monotonic
            with monkeypatch.context() as patch:
                patch.setattr(worker, "monotonic", lambda: clock() + 121)
                return cache_verify(
                    proof, session, mapping=mapping, progress_callback=progress_callback
                )
        return cache_verify(proof, session, mapping=mapping, progress_callback=progress_callback)

    monkeypatch.setattr(worker.TimelineCacheFence, "verify", stop_during_cache_fence)
    if source_failure:
        with pytest.raises(ValueError, match="Injected source verification failure"):
            execute_materialization_run(
                run_id=run.id, lease=_Lease(), lease_token=claimed.lease_token
            )
        assert source_leases and all(lease.closed for lease in source_leases)
        assert current_lease() is None
        assert outputs(db_session, mapping.id) == before
        return
    if stale:
        with pytest.raises(ValueError, match="stale for current fast readers"):
            execute_materialization_run(
                run_id=run.id, lease=_Lease(), lease_token=claimed.lease_token
            )
        assert "source_timeline_verification" not in run.execution_options
        return
    if interrupt:
        with pytest.raises(
            ValueError,
            match=(
                "Timeline output changed"
                if interrupt == "revision"
                else "transaction time bound"
                if interrupt == "deadline"
                else "cache output changed"
                if interrupt == "own_cache"
                else "Injected interruption"
            ),
        ):
            execute_materialization_run(
                run_id=run.id, lease=_Lease(), lease_token=claimed.lease_token
            )
        db_session.expire_all()
        fail_run(
            db_session,
            RUN_KIND,
            run.id,
            lease_token=claimed.lease_token,
            error="Injected interruption after committed repairs",
        )
        db_session.commit()
    else:
        execute_materialization_run(run_id=run.id, lease=_Lease(), lease_token=claimed.lease_token)
    db_session.expire_all()
    if interrupt:
        if interrupt in {"cache", "deadline"}:
            assert cache_calls == 1 and calls == 0
        assert run.status == "failed"
        assert "source_timeline_verification" not in run.execution_options
        progress = run.execution_options["timeline_repair_progress"]
        assert len(progress["source_ids"]) == 1 and progress["cells"] > 0
        repaired_outputs = outputs(db_session, mapping.id)
        if interrupt == "revision":
            assert [row[0] for row in repaired_outputs["entities"]] == [
                row[0] for row in before["entities"]
            ]
            # The deliberate concurrent UPDATE changes ctid, but no user values.
            before["entities"] = repaired_outputs["entities"]
        stopped = run
        run = resume_timeline_recovery(
            db_session, mapping=mapping, table=table, prior_run_id=stopped.id
        )
        assert run.execution_options["timeline_repair_progress"] == progress
        db_session.commit()
        claimed = claim_run(db_session, RUN_KIND, run.id)
        assert isinstance(claimed, Claimed)
        db_session.commit()
        execute_materialization_run(run_id=run.id, lease=_Lease(), lease_token=claimed.lease_token)
        db_session.expire_all()
        assert run.execution_options["timeline_repair_progress"] == progress
        assert outputs(db_session, mapping.id) == repaired_outputs
        assert stopped.status == "failed"
    assert run.status == "completed"
    assert run.execution_options["source_timeline_verification"]["complete"]
    from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
    from backend.modules.ontology.tabular_mapping.property_index_runs import PROPERTY_INDEX_RUN_KIND
    from backend.workers.tabular_property_index import execute_property_index_run

    child = db_session.exec(
        select(TabularOntologyPropertyIndexRun).where(
            TabularOntologyPropertyIndexRun.materialization_run_id == run.id
        )
    ).one()
    assert child.status == "queued_v2" and child.rows_total == 2
    assert run.execution_options["property_index_work"]["selection"] == "full"
    from backend.modules.ontology.projection.materialization_run_cancellation import (
        MaterializationRefreshPaused,
        require_automatic_refresh_allowed,
    )

    with pytest.raises(MaterializationRefreshPaused):
        require_automatic_refresh_allowed(run, trigger_kind="scheduled", session=db_session)
    monkeypatch.setattr("backend.workers.tabular_property_index.progress_session", session_factory)
    index_claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, child.id)
    assert isinstance(index_claim, Claimed)
    db_session.commit()
    execute_property_index_run(run_id=child.id, lease=_Lease(), lease_token=index_claim.lease_token)
    db_session.expire_all()
    assert child.status == "completed"
    assert run.execution_options["property_index_coverage"]["entity_count"] == 2
    require_automatic_refresh_allowed(run, trigger_kind="scheduled", session=db_session)
    after = outputs(db_session, mapping.id)
    for name in before:
        if name != "entity_timeseries_source_cache":
            assert after[name] == before[name]
    assert len(after["entity_timeseries_source_cache"]) == 2
    assert before["entity_timeseries_source_cache"][0] in after["entity_timeseries_source_cache"]
    assert prior.status == "cancelled" and prior.error == "interrupted before cache completion"

    assert source_leases and all(lease.closed for lease in source_leases)
    assert current_lease() is None
