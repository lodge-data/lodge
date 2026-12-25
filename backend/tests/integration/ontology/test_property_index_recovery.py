"""Exact completed-parent recovery remains a child-only, auditable operation."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import delete
from sqlmodel import col, select

from backend.core.runtime import Claimed, claim_run
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunEntity
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.projection.async_runs import (
    POST_COMMIT_MATERIALIZATION_DISPATCHES,
    enqueue_materialization_run,
)
from backend.modules.ontology.projection.materialization_baseline import (
    MaterializationRebuildConflict,
)
from backend.modules.ontology.projection.materialization_semantics import (
    stamp_relationship_semantics,
)
from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
    GRAPH_REFRESH_OPTION,
    defer_or_enqueue_graph_refresh,
)
from backend.modules.ontology.tabular_mapping.property_index_recovery import (
    POST_COMMIT_PROPERTY_INDEX_DISPATCHES,
)
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    PROPERTY_INDEX_RUN_KIND,
    schedule_property_index_run,
)
from backend.tests.support.owner_privileges import schema_owner
from backend.tests.unit.tabular.test_tabular_property_index_runs import _graph_run, _Lease
from backend.workers.tabular_property_index import execute_property_index_run

pytestmark = pytest.mark.integration


def _fixture(session, project, monkeypatch):
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain", lambda *a, **k: None
    )
    parent, entities = _graph_run(session, project, entity_count=2)
    mapping = session.get(TabularOntologyMapping, parent.mapping_id)
    table = session.get(DataTable, parent.datatable_id)
    parent.completed_at = utcnow() + timedelta(seconds=1)
    parent.execution_options = stamp_relationship_semantics({}, mapping)
    generation = uuid.uuid4()
    for ordinal, entity in enumerate(entities):
        session.add(
            TabularMaterializationRunEntity(
                run_id=parent.id,
                generation=generation,
                ordinal=ordinal,
                row_key=str(ordinal),
                entity_id=entity.id,
                contribution_id=uuid.uuid4(),
                changed=True,
            )
        )
    session.flush()
    child = schedule_property_index_run(
        session, materialization_run=parent, rows_total=2, scratch_generation=generation
    )
    defer_or_enqueue_graph_refresh(session, parent)
    session.commit()
    return parent, child, mapping, table


def _admit(session, parent, mapping, table):
    result = enqueue_materialization_run(
        session, mapping=mapping, datatable=table, tenant_id=parent.tenant_id, actor_id=None
    )
    assert result.id == parent.id
    assert not session.info.get(POST_COMMIT_MATERIALIZATION_DISPATCHES)
    return result


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_terminal_recovery_preserves_history_and_survives_scratch_loss(
    db_session, session_factory, project, monkeypatch, status
):
    parent, old, mapping, table = _fixture(db_session, project, monkeypatch)
    old.status = status
    old.error = "original failure"
    old.attempt_count = 5
    old.deadline_at = utcnow() - timedelta(days=1)
    old.cancel_requested_at = utcnow()
    db_session.add(old)
    db_session.execute(delete(TabularMaterializationRunEntity))
    db_session.commit()
    _admit(db_session, parent, mapping, table)
    pending = db_session.info.pop(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)
    assert len(pending) == 1
    replacement = db_session.get(TabularOntologyPropertyIndexRun, next(iter(pending))[0])
    assert replacement.replaces_run_id == old.id
    assert replacement.attempt_count == 0 and replacement.cancel_requested_at is None
    assert replacement.rows_total == 2
    assert old.status == status and old.error == "original failure" and old.attempt_count == 5
    assert not old.is_current
    db_session.commit()
    _admit(db_session, parent, mapping, table)
    assert not db_session.info.get(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, replacement.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    monkeypatch.setattr("backend.workers.runtime.get_session", session_factory)
    monkeypatch.setattr("backend.workers.tabular_property_index.progress_session", session_factory)
    execute_property_index_run(run_id=replacement.id, lease=_Lease(), lease_token=claim.lease_token)
    db_session.expire_all()
    assert replacement.status == "completed" and replacement.rows_processed == 2
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "enqueued"


@pytest.mark.parametrize("status", ["queued", "running", "stalled"])
def test_active_or_successful_child_coalesces(db_session, project, monkeypatch, status):
    parent, child, mapping, table = _fixture(db_session, project, monkeypatch)
    child.status = status
    db_session.add(child)
    db_session.commit()
    _admit(db_session, parent, mapping, table)
    assert not db_session.info.get(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)
    assert db_session.exec(select(TabularOntologyPropertyIndexRun)).all() == [child]


def test_missing_child_uses_certified_selection(db_session, project, monkeypatch):
    parent, child, mapping, table = _fixture(db_session, project, monkeypatch)
    db_session.delete(child)
    db_session.commit()
    _admit(db_session, parent, mapping, table)
    new_id, _ = next(iter(db_session.info[POST_COMMIT_PROPERTY_INDEX_DISPATCHES]))
    assert str(new_id) == parent.execution_options[GRAPH_REFRESH_OPTION]["child_run_id"]
    assert db_session.get(TabularOntologyPropertyIndexRun, new_id).rows_total == 2


@pytest.mark.parametrize("reason", ["superseded"])
def test_uncertified_or_superseded_fails_closed(db_session, project, monkeypatch, reason):
    parent, child, mapping, table = _fixture(db_session, project, monkeypatch)
    child.status = "failed"
    options = dict(parent.execution_options)
    if reason == "legacy":
        options.pop("property_index_work")
    else:
        options[GRAPH_REFRESH_OPTION] = {**options[GRAPH_REFRESH_OPTION], "state": "superseded"}
    parent.execution_options = options
    db_session.add_all([parent, child])
    db_session.commit()
    with pytest.raises(MaterializationRebuildConflict):
        _admit(db_session, parent, mapping, table)
    assert not db_session.info.get(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)


def test_later_delta_inherits_uncommitted_suffix_before_graph_release(
    db_session, session_factory, project, monkeypatch
):
    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
    from backend.models.tables.tabular_property_index import TabularPropertyIndexWorkEntity

    parent, old, mapping, table = _fixture(db_session, project, monkeypatch)
    work = TabularPropertyIndexWorkEntity
    ids = db_session.exec(
        select(work.entity_id)
        .where(col(work.materialization_run_id) == parent.id)
        .order_by(col(work.entity_id))
    ).all()
    old.status = "failed"
    old.cursor_entity_id = ids[0]
    old.rows_processed = 1
    old.work_units_done = 1
    db_session.add(old)
    newer = TabularOntologyMaterializationRun(
        tenant_id=parent.tenant_id,
        project_id=parent.project_id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="completed",
        completed_at=utcnow(),
        execution_options={"input_delta": {"mode": "incremental"}},
    )
    db_session.add(newer)
    db_session.flush()
    generation = uuid.uuid4()
    db_session.add(
        TabularMaterializationRunEntity(
            run_id=newer.id,
            generation=generation,
            ordinal=0,
            row_key="appended",
            entity_id=ids[0],
            contribution_id=uuid.uuid4(),
            changed=True,
        )
    )
    db_session.flush()
    replacement = schedule_property_index_run(
        db_session, materialization_run=newer, rows_total=1, scratch_generation=generation
    )
    assert replacement.rows_total == 2
    defer_or_enqueue_graph_refresh(db_session, newer)
    db_session.commit()
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "superseded"
    assert newer.execution_options[GRAPH_REFRESH_OPTION]["state"] == "waiting"
    assert (
        db_session.exec(
            select(work.entity_id)
            .where(col(work.materialization_run_id) == newer.id)
            .order_by(col(work.entity_id))
        ).all()
        == ids
    )
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, replacement.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    monkeypatch.setattr("backend.workers.runtime.get_session", session_factory)
    monkeypatch.setattr("backend.workers.tabular_property_index.progress_session", session_factory)
    execute_property_index_run(run_id=replacement.id, lease=_Lease(), lease_token=claim.lease_token)
    db_session.expire_all()
    assert replacement.status == "completed" and replacement.rows_processed == 2
    assert newer.execution_options[GRAPH_REFRESH_OPTION]["state"] == "enqueued"
    assert old.status == "failed" and old.rows_processed == 1
    from backend.modules.ontology.tabular_mapping.property_index_work_cleanup import (
        reclaim_property_index_work,
    )

    # B indexing, not B parent completion, satisfies both ledgers.
    assert sum(reclaim_property_index_work(db_session, batch_size=1) for _ in range(5)) == 4


@pytest.mark.parametrize("status", ["queued_v2", "running_v2", "stalled_v2"])
def test_old_worker_cannot_claim_or_reclaim_protocol_v2(db_session, project, monkeypatch, status):
    from dataclasses import replace

    from backend.core.runtime import Refused
    from backend.core.runtime.contract import RunStatusVocabulary
    from backend.models.tables.tabular_ontology_schemas import TabularOntologyPropertyIndexRunRead

    parent, child, _, _ = _fixture(db_session, project, monkeypatch)
    child.status = status
    child.lease_expires_at = utcnow() - timedelta(hours=1)
    db_session.add(child)
    db_session.commit()
    old_kind = replace(
        PROPERTY_INDEX_RUN_KIND,
        statuses=RunStatusVocabulary(
            queued=("queued",),
            running="running",
            stalled="stalled",
            failed="failed",
            terminal=("completed", "failed", "cancelled"),
        ),
    )
    assert isinstance(claim_run(db_session, old_kind, child.id), Refused)
    assert TabularOntologyPropertyIndexRunRead.model_validate(child).status == status.removesuffix(
        "_v2"
    )
    assert isinstance(claim_run(db_session, PROPERTY_INDEX_RUN_KIND, child.id), Claimed)


def test_work_cleanup_preserves_failure_and_batches_success(db_session, project, monkeypatch):
    from backend.modules.ontology.tabular_mapping.property_index_work_cleanup import (
        reclaim_property_index_work,
    )

    parent, child, _, _ = _fixture(db_session, project, monkeypatch)
    child.status = "failed"
    db_session.add(child)
    db_session.commit()
    assert reclaim_property_index_work(db_session, batch_size=1) == 0
    child.status = "completed"
    child.rows_processed = child.rows_total
    db_session.add(child)
    from backend.modules.ontology.tabular_mapping.property_index_coverage import publish_coverage

    publish_coverage(db_session, child)
    db_session.flush()
    assert reclaim_property_index_work(db_session, batch_size=1) == 1
    assert reclaim_property_index_work(db_session, batch_size=1) == 1
    assert reclaim_property_index_work(db_session, batch_size=1) == 0


def test_work_cleanup_page_spans_satisfied_runs(db_session, project, monkeypatch):
    from backend.modules.ontology.tabular_mapping.property_index_coverage import publish_coverage
    from backend.modules.ontology.tabular_mapping.property_index_work_cleanup import (
        reclaim_property_index_work,
    )

    # Two satisfied runs with two work rows each: a page larger than the first
    # run must continue into the next one rather than stop at a run boundary.
    for _ in range(2):
        _, child, _, _ = _fixture(db_session, project, monkeypatch)
        child.status = "completed"
        child.rows_processed = child.rows_total
        db_session.add(child)
        publish_coverage(db_session, child)
        db_session.flush()

    assert reclaim_property_index_work(db_session, batch_size=3) == 3
    assert reclaim_property_index_work(db_session, batch_size=3) == 1
    assert reclaim_property_index_work(db_session, batch_size=3) == 0


@pytest.mark.parametrize(
    "corruption", ["missing_id", "cursor", "scope", "manifest_generation", "manifest_count"]
)
def test_recovery_rejects_incomplete_selection_and_checkpoint(
    db_session, project, monkeypatch, corruption
):
    from backend.models.tables.tabular_property_index import TabularPropertyIndexWorkEntity

    parent, child, mapping, table = _fixture(db_session, project, monkeypatch)
    child.status = "failed"
    if corruption == "missing_id":
        db_session.execute(
            delete(TabularPropertyIndexWorkEntity).where(
                col(TabularPropertyIndexWorkEntity.materialization_run_id) == parent.id
            )
        )
    elif corruption == "cursor":
        child.rows_processed = 1
    elif corruption.startswith("manifest_"):
        manifest = dict(parent.execution_options["property_index_work"])
        manifest["generation" if corruption == "manifest_generation" else "entity_count"] = (
            "invalid"
        )
        parent.execution_options = {**parent.execution_options, "property_index_work": manifest}
        db_session.add(parent)
    else:
        child.tenant_id = uuid.uuid4()
    db_session.add(child)
    db_session.commit()
    with pytest.raises(MaterializationRebuildConflict):
        _admit(db_session, parent, mapping, table)
    assert child.is_current
    assert not db_session.info.get(POST_COMMIT_PROPERTY_INDEX_DISPATCHES)


def test_migration_roundtrip_and_retention_guard(db_session, project, monkeypatch):
    import importlib

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import text

    migration = importlib.import_module("backend.migrations.versions.0546_property_index_recovery")
    monkeypatch.setattr(
        migration, "op", Operations(MigrationContext.configure(db_session.connection()))
    )
    with schema_owner(db_session):
        migration.downgrade()
        migration.upgrade()
    predicate = db_session.execute(
        text(
            "SELECT pg_get_expr(indpred, indrelid) FROM pg_index "
            "WHERE indexrelid='uq_tabular_property_index_materialization'::regclass"
        )
    ).scalar_one()
    assert predicate == "is_current"
    _fixture(db_session, project, monkeypatch)
    with pytest.raises(RuntimeError, match="Retained property index work"):
        migration.downgrade()


@pytest.mark.parametrize("corruption", ["missing_id", "cursor"])
def test_incomplete_inherited_work_rolls_back_new_selection(
    db_session, project, monkeypatch, corruption
):
    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
    from backend.models.tables.tabular_property_index import TabularPropertyIndexWorkEntity

    parent, child, mapping, table = _fixture(db_session, project, monkeypatch)
    child.status = "failed"
    if corruption == "missing_id":
        db_session.execute(
            delete(TabularPropertyIndexWorkEntity).where(
                col(TabularPropertyIndexWorkEntity.materialization_run_id) == parent.id
            )
        )
    else:
        child.rows_processed = 1
    db_session.add(child)
    newer = TabularOntologyMaterializationRun(
        tenant_id=parent.tenant_id,
        project_id=parent.project_id,
        mapping_id=mapping.id,
        datatable_id=table.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
    )
    db_session.add(newer)
    db_session.commit()
    with pytest.raises(ValueError):
        with db_session.begin_nested():
            schedule_property_index_run(
                db_session, materialization_run=newer, rows_total=0, scratch_generation=uuid.uuid4()
            )
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "waiting"
    assert (
        db_session.exec(
            select(TabularPropertyIndexWorkEntity).where(
                col(TabularPropertyIndexWorkEntity.materialization_run_id) == newer.id
            )
        ).all()
        == []
    )
    assert (
        db_session.exec(
            select(TabularOntologyPropertyIndexRun).where(
                col(TabularOntologyPropertyIndexRun.materialization_run_id) == newer.id
            )
        ).all()
        == []
    )
