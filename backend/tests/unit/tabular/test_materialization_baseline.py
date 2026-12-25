"""Certified baselines and explicit rebuild admission use scoped persisted inputs."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.projection import materialization_baseline as baseline
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import _table_and_mapping


def _history(session, project):
    table, mapping = _table_and_mapping(session, project)
    now = utcnow()
    transactions = [
        DataTableTransaction(
            tenant_id=project.tenant_id,
            datatable_id=table.id,
            transaction_type="snapshot",
            parquet_object_key=f"test/{i}",
            idempotency_key=str(uuid.uuid4()),
            committed_at=now - timedelta(minutes=3 - i),
        )
        for i in range(2)
    ]
    session.add_all(transactions)
    session.flush()
    table.live_transaction_id = transactions[1].id
    session.add(table)
    session.flush()
    prior = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
        source_transaction_id=transactions[0].id,
        status="completed",
        started_at=now + timedelta(seconds=1),
        completed_at=now + timedelta(seconds=2),
        execution_options={"include_inferred_relationships": False},
    )
    current = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
        source_transaction_id=transactions[1].id,
        status="queued",
        started_at=now + timedelta(seconds=3),
        execution_options={"include_inferred_relationships": False},
    )
    session.add_all([prior, current])
    session.commit()
    return table, mapping, prior, current


def test_baseline_accepts_observations_but_does_not_certify_transaction_ancestry(
    db_session, project
):
    table, mapping, prior, current = _history(db_session, project)
    # The transactions intentionally have no parent link: ancestry is the reader's obligation.
    prior.execution_options = {
        **prior.execution_options,
        "force_rebuild": True,
        "stage_timings": {"seconds": 1},
        "input_delta": {"baseline_run_id": "old"},
        "runtime_plan": {"shards": 2},
        "large_run_policy": {"mode": "bounded"},
    }
    # Who asked and why the sweep queued it are observations too.
    current.execution_options = {
        **current.execution_options,
        "trigger_kind": "scheduled",
        "materialization_context": {
            "source": baseline.FRESHNESS_CONTEXT_SOURCE,
            "reason": "source_transaction_changed",
            "previous_materialization_run_id": str(prior.id),
            "live_transaction_id": str(current.source_transaction_id),
        },
    }
    db_session.add_all([prior, current])
    db_session.commit()
    assert (
        baseline.certified_incremental_baseline(
            db_session,
            run=current,
            mapping=mapping,
            datatable=table,
        ).id
        == prior.id
    )


@pytest.mark.parametrize(
    "difference",
    [
        "force",
        "failed_rows",
        "failure_samples",
        "stale_mapping",
        "schema",
        "same_source",
        "missing_source",
        "context",
        "policy",
        "tenant",
        "project",
        "branch",
        "source_advanced",
        "mapping_version",
        "completion_after_start",
    ],
)
def test_baseline_fails_closed_on_uncertified_inputs(db_session, project, difference):
    table, mapping, prior, current = _history(db_session, project)
    if difference == "force":
        current.execution_options = {"force_rebuild": True}
    elif difference == "failed_rows":
        prior.failed_row_count = 1
    elif difference == "failure_samples":
        prior.failures = [{"error": "rejected"}]
    elif difference == "stale_mapping":
        mapping.updated_at = current.started_at
    elif difference == "schema":
        prior.schema_fingerprint = "old"
    elif difference == "same_source":
        prior.source_transaction_id = current.source_transaction_id
    elif difference == "missing_source":
        current.source_transaction_id = None
    elif difference in {"context", "policy"}:
        key = {
            "context": "materialization_context",
            "policy": "projection_policy",
        }[difference]
        current.execution_options = {**current.execution_options, key: {"changed": True}}
    elif difference == "tenant":
        current.tenant_id = uuid.uuid4()
    elif difference == "project":
        current.project_id = uuid.uuid4()
    elif difference == "branch":
        current.project_branch_id = uuid.uuid4()
    elif difference == "source_advanced":
        table.live_transaction_id = prior.source_transaction_id
    elif difference == "mapping_version":
        current.mapping_id = uuid.uuid4()
    else:
        prior.completed_at = current.started_at + timedelta(seconds=1)
    # Invalid UUIDs test the pre-query scope guard without creating invalid FK rows.
    with db_session.no_autoflush:
        assert (
            baseline.certified_incremental_baseline(
                db_session,
                run=current,
                mapping=mapping,
                datatable=table,
            )
            is None
        )


@pytest.mark.parametrize("state", ["missing_pin", "changed", "running", "equal"])
def test_baseline_requires_current_completed_dependency_pins(
    db_session, project, monkeypatch, state
):
    table, mapping, prior, current = _history(db_session, project)
    dependency = {
        "mapping_id": str(uuid.uuid4()),
        "mapping_schema_fingerprint": "v1",
        "mapping_updated_at": utcnow().isoformat(),
        "latest_run_id": str(uuid.uuid4()),
        "latest_run_status": "completed",
        "latest_source_transaction_id": str(uuid.uuid4()),
    }
    old = [dict(dependency)]
    if state == "running":
        dependency["latest_run_status"] = "running"
        old = [dict(dependency)]
    elif state == "changed":
        dependency["latest_run_id"] = str(uuid.uuid4())
    prior.execution_options = {"relationship_dependency_fingerprint": old}
    current.execution_options = (
        {} if state == "missing_pin" else {"relationship_dependency_fingerprint": [dependency]}
    )
    monkeypatch.setattr(
        baseline, "relationship_dependency_fingerprint", lambda *_a, **_k: [dependency]
    )
    db_session.add(prior)
    db_session.commit()
    found = baseline.certified_incremental_baseline(
        db_session,
        run=current,
        mapping=mapping,
        datatable=table,
    )
    assert (found is not None) == (state == "equal")


@pytest.mark.parametrize(
    "state",
    [
        "queued",
        "running",
        "stalled",
        "retried",
        "prepared",
        "cursor",
        "runtime_plan",
        "input_delta",
    ],
)
def test_force_request_cannot_attach_to_weaker_admitted_work(db_session, project, state):
    table, mapping = _table_and_mapping(db_session, project)
    args = dict(mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None)
    run = enqueue_materialization_run(db_session, **args)
    if state in {"running", "stalled"}:
        run.status = state
    elif state == "retried":
        run.attempt_count = 1
    elif state in {"runtime_plan", "input_delta"}:
        run.execution_options = {state: {"admitted": True}}
    elif state == "prepared":
        db_session.add(
            TabularMaterializationPreparationCursor(
                run_id=run.id,
                generation=uuid.uuid4(),
                aggregation="row_per_entity",
                prepared_row_count=1,
                stream_fingerprint="old",
                head_row_keys_checksum="old",
            )
        )
    elif state == "cursor":
        db_session.add(
            TabularMaterializationRunCursor(
                run_id=run.id,
                rows_committed=1,
                batch_seq=1,
                stream_fingerprint="old",
                head_row_keys_checksum="old",
                scratch_generation=uuid.uuid4(),
            )
        )
    db_session.add(run)
    db_session.commit()
    if state == "queued":
        upgraded = enqueue_materialization_run(db_session, **args, force_rebuild=True)
        assert upgraded.id == run.id
        assert upgraded.execution_options["force_rebuild"] is True
        upgraded.status = "running"
        db_session.add(upgraded)
        db_session.commit()
        assert enqueue_materialization_run(db_session, **args, force_rebuild=True).id == run.id
    else:
        with pytest.raises(baseline.MaterializationRebuildConflict):
            enqueue_materialization_run(db_session, **args, force_rebuild=True)


def test_new_forced_run_persists_rebuild_request(db_session, project):
    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        force_rebuild=True,
    )
    db_session.commit()
    db_session.refresh(run)
    assert run.execution_options["force_rebuild"] is True


def test_materialize_route_reports_rebuild_conflict(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from backend.api.tabular_ontology import mappings as api
    from backend.api.tabular_ontology.models import MaterializeBody

    mapping = SimpleNamespace(id=uuid.uuid4(), status="active")
    monkeypatch.setattr(api, "get_session", lambda: nullcontext(None))
    monkeypatch.setattr(
        api, "_mapping_or_404", lambda *_a, **_k: (mapping, None, SimpleNamespace(tenant_id=None))
    )
    monkeypatch.setattr(api, "add_partition_key", lambda *_a: None)
    monkeypatch.setattr(api, "parse_actor", lambda *_a: None)

    def conflict(*_a, **_k):
        raise baseline.MaterializationRebuildConflict("already started")

    monkeypatch.setattr(api, "enqueue_materialization_run", conflict)
    with pytest.raises(HTTPException) as exc:
        api.materialize_tabular_mapping(mapping.id, MaterializeBody(force_rebuild=True), None)
    assert exc.value.status_code == 409


def test_baseline_rejects_prior_run_outside_tenant_scope(db_session, project):
    table, mapping, prior, current = _history(db_session, project)
    prior.tenant_id = None
    db_session.add(prior)
    db_session.commit()
    assert (
        baseline.certified_incremental_baseline(
            db_session,
            run=current,
            mapping=mapping,
            datatable=table,
        )
        is None
    )


def _intervening(session, prior, current, **values):
    # The database permits only one active mapping run. Exercise the helper
    # against a finished current row when classifying another active request.
    current.status = "failed"
    session.add(current)
    session.flush()
    candidate = TabularOntologyMaterializationRun(
        tenant_id=current.tenant_id,
        project_id=current.project_id,
        mapping_id=current.mapping_id,
        datatable_id=current.datatable_id,
        schema_fingerprint=current.schema_fingerprint,
        source_transaction_id=current.source_transaction_id,
        started_at=prior.started_at + timedelta(seconds=1),
        status="failed",
    )
    for key, value in values.items():
        setattr(candidate, key, value)
    session.add(candidate)
    session.commit()
    return candidate


@pytest.mark.parametrize(
    ("status", "attempts", "extra", "blocks"),
    [
        ("failed", 0, {}, True),
        ("cancelled", 0, {}, True),
        ("completed_with_errors", 0, {}, True),
        ("running", 0, {}, True),
        ("stalled", 0, {}, True),
        ("queued", 1, {}, True),
        ("queued", 0, {}, False),
        ("queued", 0, {"rows_processed": 1}, True),
        ("queued", 0, {"lease_token": uuid.uuid4()}, True),
        ("queued", 0, {"execution_options": {"input_delta": {}}}, True),
        ("queued", 0, {"execution_options": {"runtime_plan": {}}}, True),
    ],
)
def test_baseline_rejects_intervening_writes_including_legacy_sync_failure(
    db_session, project, status, attempts, extra, blocks
):
    table, mapping, prior, current = _history(db_session, project)
    _intervening(db_session, prior, current, status=status, attempt_count=attempts, **extra)
    assert (
        baseline.has_intervening_materialization_attempt(db_session, baseline=prior, run=current)
        is blocks
    )
    found = baseline.certified_incremental_baseline(
        db_session, run=current, mapping=mapping, datatable=table
    )
    assert (found is None) is blocks


@pytest.mark.parametrize("cursor_kind", ["prepared", "rows"])
def test_queued_run_with_durable_work_is_not_pristine(db_session, project, cursor_kind):
    table, mapping, prior, current = _history(db_session, project)
    candidate = _intervening(db_session, prior, current, status="queued")
    if cursor_kind == "prepared":
        cursor = TabularMaterializationPreparationCursor(
            run_id=candidate.id,
            generation=uuid.uuid4(),
            aggregation="row_per_entity",
            prepared_row_count=1,
            stream_fingerprint="old",
            head_row_keys_checksum="old",
        )
    else:
        cursor = TabularMaterializationRunCursor(
            run_id=candidate.id,
            scratch_generation=uuid.uuid4(),
            rows_committed=1,
            batch_seq=1,
            stream_fingerprint="old",
            head_row_keys_checksum="old",
        )
    db_session.add(cursor)
    db_session.commit()
    assert (
        baseline.certified_incremental_baseline(
            db_session, run=current, mapping=mapping, datatable=table
        )
        is None
    )


@pytest.mark.parametrize("boundary", ["before", "at_baseline", "at_current", "after"])
def test_intervening_attempt_time_boundaries(db_session, project, boundary):
    _table, _mapping, prior, current = _history(db_session, project)
    at = {
        "before": prior.started_at - timedelta(seconds=1),
        "at_baseline": prior.started_at,
        "at_current": current.started_at,
        "after": current.started_at + timedelta(seconds=1),
    }[boundary]
    _intervening(db_session, prior, current, started_at=at)
    assert baseline.has_intervening_materialization_attempt(
        db_session, baseline=prior, run=current
    ) is (boundary in {"at_baseline", "at_current"})


@pytest.mark.parametrize("scope", ["mapping", "datatable", "project", "tenant", "branch"])
def test_intervening_attempt_from_other_scope_is_ignored(db_session, project, scope):
    from backend.models.project_branches import ProjectBranch
    from backend.models.projects.projects import Project

    table, mapping, prior, current = _history(db_session, project)
    candidate = _intervening(db_session, prior, current)
    if scope in {"mapping", "datatable"}:
        other_table, other_mapping = _table_and_mapping(db_session, project)
        if scope == "mapping":
            candidate.mapping_id = other_mapping.id
        else:
            candidate.datatable_id = other_table.id
    elif scope == "project":
        other = Project(
            name="Other baseline scope", owner_id=project.owner_id, tenant_id=project.tenant_id
        )
        db_session.add(other)
        db_session.flush()
        candidate.project_id = other.id
    elif scope == "tenant":
        candidate.tenant_id = None
    else:
        branch = ProjectBranch(
            name="other-baseline", project_id=project.id, tenant_id=project.tenant_id
        )
        db_session.add(branch)
        db_session.flush()
        from backend.core.ontology.branch_scope import selected_branch_scope

        db_session.refresh(candidate)
        values = candidate.model_dump(exclude={"id", "project_branch_id"})
        db_session.delete(candidate)
        db_session.flush()
        with selected_branch_scope(branch.id):
            db_session.add(TabularOntologyMaterializationRun(**values, project_branch_id=branch.id))
            db_session.flush()
        db_session.commit()
        assert not baseline.has_intervening_materialization_attempt(
            db_session, baseline=prior, run=current
        )
        return
    db_session.add(candidate)
    db_session.commit()
    assert not baseline.has_intervening_materialization_attempt(
        db_session, baseline=prior, run=current
    )
    assert (
        baseline.certified_incremental_baseline(
            db_session, run=current, mapping=mapping, datatable=table
        ).id
        == prior.id
    )
