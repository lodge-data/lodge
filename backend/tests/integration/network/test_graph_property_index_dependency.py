"""Graph scheduling waits durably for its exact property-index dependency."""

import uuid
from datetime import timedelta

import pytest
from sqlmodel import select

from backend.core.runtime import Claimed, claim_run
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.asset_graph.assets.network_graph_projection import (
    WRITE_DEBOUNCE,
    enqueue_network_projection_recompute,
)
from backend.modules.asset_graph.dispatch.status import has_due_retry_rows, next_retry_rows
from backend.modules.ontology.projection.materialization_baseline import (
    semantic_materialization_options,
)
from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
    GRAPH_REFRESH_OPTION,
    defer_or_enqueue_graph_refresh,
    release_property_index_graph_refresh,
)
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    PROPERTY_INDEX_RUN_KIND,
    schedule_property_index_run,
)
from backend.tests.unit.tabular.test_tabular_property_index_runs import _graph_run, _Lease
from backend.workers.tabular_property_index import execute_property_index_run

pytestmark = pytest.mark.integration


@pytest.fixture
def offers(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda *a, **kw: calls.append((a, kw)),
    )
    return calls


def _after_write_window():
    """When a write-driven refresh is due: writes debounce, the gate is separate."""
    return utcnow() + WRITE_DEBOUNCE + timedelta(seconds=1)


def _waiting(session, project):
    parent, _ = _graph_run(session, project)
    child = schedule_property_index_run(session, materialization_run=parent, rows_total=0)
    defer_or_enqueue_graph_refresh(session, parent)
    session.commit()
    return parent, child


@pytest.mark.parametrize("status", ["queued", "queued_v2", "running", "running_v2", "stalled"])
def test_reader_queue_and_retry_wait_without_spending_attempts(db_session, project, offers, status):
    parent, child = _waiting(db_session, project)
    child.status = status
    row = enqueue_network_projection_recompute(
        db_session, project=project, source="reader", reader_poll=True
    )
    row.attempts = 2
    db_session.add_all([row, child])
    db_session.commit()
    assert not has_due_retry_rows(db_session, now=utcnow())
    assert next_retry_rows(db_session, now=utcnow(), limit=10) == []
    db_session.refresh(row)
    assert row.status == "queued" and row.attempts == 2
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["child_run_id"] == str(child.id)


@pytest.mark.parametrize("child_status", ["failed", "cancelled"])
def test_an_overdue_row_behind_a_terminal_child_is_claimed(
    db_session, project, offers, child_status
):
    """A failed or cancelled index run cannot finish; the graph must not wait on it.

    Reproduces a production queue: the projection row was ``queued`` with
    ``attempts=0`` and ``next_attempt_at`` hours overdue, behind a completed
    materialization whose marker still said ``waiting`` on a failed child.
    """
    parent, child = _waiting(db_session, project)
    child.status = child_status
    row = enqueue_network_projection_recompute(
        db_session, project=project, source="sensor", reader_poll=True
    )
    row.next_attempt_at = utcnow() - timedelta(hours=15)
    row.attempts = 0
    db_session.add_all([row, child])
    db_session.commit()
    assert has_due_retry_rows(db_session, now=utcnow())
    claimed = next_retry_rows(db_session, now=utcnow(), limit=10)
    assert [item.id for item in claimed] == [row.id]
    # Admission does not falsify the failed index or erase its evidence.
    db_session.refresh(parent)
    assert parent.execution_options[GRAPH_REFRESH_OPTION] == {
        "child_run_id": str(child.id),
        "state": "waiting",
    }
    assert child.status == child_status


@pytest.mark.parametrize("mapping_status", ["active", "retired", "superseded", "purged"])
@pytest.mark.parametrize("child_status", ["failed", "cancelled", "completed", "running_v2"])
def test_only_an_active_child_blocks_whatever_the_mapping_status(
    db_session, project, offers, mapping_status, child_status
):
    from backend.models.tables.tabular_ontology import TabularOntologyMapping

    parent, child = _waiting(db_session, project)
    mapping = db_session.get(TabularOntologyMapping, parent.mapping_id)
    mapping.status = mapping_status
    child.status = child_status
    row = enqueue_network_projection_recompute(
        db_session, project=project, source="reader", reader_poll=True
    )
    db_session.add_all([mapping, child, row])
    db_session.commit()
    ready = child_status != "running_v2"
    assert has_due_retry_rows(db_session, now=utcnow()) is ready
    assert [item.id for item in next_retry_rows(db_session, now=utcnow(), limit=10)] == (
        [row.id] if ready else []
    )
    db_session.refresh(parent)
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "waiting"
    assert child.status == child_status


@pytest.mark.parametrize("mismatch", ["current", "mapping_tenant", "child_tenant"])
def test_an_active_named_child_blocks_even_with_inconsistent_scope(
    db_session, project, offers, mismatch
):
    from backend.models.tables.tabular_ontology import TabularOntologyMapping

    parent, child = _waiting(db_session, project)
    mapping = db_session.get(TabularOntologyMapping, parent.mapping_id)
    child.status = "running_v2"
    if mismatch == "current":
        child.is_current = False
    elif mismatch == "mapping_tenant":
        assert parent.tenant_id is not None
        mapping.tenant_id = None
    else:
        assert parent.tenant_id is not None
        child.tenant_id = None
    row = enqueue_network_projection_recompute(
        db_session, project=project, source="reader", reader_poll=True
    )
    db_session.add_all([mapping, child, row])
    db_session.commit()
    assert not has_due_retry_rows(db_session, now=utcnow())
    assert next_retry_rows(db_session, now=utcnow(), limit=10) == []


def test_a_marker_naming_no_run_does_not_block(db_session, project, offers):
    parent, child = _waiting(db_session, project)
    child.status = "running_v2"
    parent.execution_options = {
        **parent.execution_options,
        GRAPH_REFRESH_OPTION: {"state": "waiting", "child_run_id": str(uuid.uuid4())},
    }
    row = enqueue_network_projection_recompute(
        db_session, project=project, source="reader", reader_poll=True
    )
    db_session.add_all([parent, child, row])
    db_session.commit()
    assert [item.id for item in next_retry_rows(db_session, now=utcnow(), limit=10)] == [row.id]


def test_child_success_is_atomic_and_coalesces_existing_retry(
    db_session, session_factory, project, offers, monkeypatch
):
    import backend.workers.runtime as runtime
    import backend.workers.tabular_property_index as worker

    parent, child = _waiting(db_session, project)
    queued = enqueue_network_projection_recompute(
        db_session, project=project, source="reader", reader_poll=True
    )
    queued.attempts = 1
    db_session.add(queued)
    db_session.commit()
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, child.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(worker, "progress_session", session_factory)
    execute_property_index_run(run_id=child.id, lease=_Lease(), lease_token=claim.lease_token)
    db_session.expire_all()
    assert child.status == "completed"
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "enqueued"
    rows = next_retry_rows(db_session, now=utcnow(), limit=10)
    assert [row.id for row in rows] == [queued.id]
    assert rows[0].attempts == 1
    count = len(offers)
    release_property_index_graph_refresh(db_session, child)
    db_session.commit()
    assert len(offers) == count
    assert db_session.exec(select(AssetGraphExecution)).all() == [queued]


def test_enqueue_error_rolls_back_success_and_preserves_pending_intent(
    db_session, session_factory, project, offers, monkeypatch
):
    import backend.modules.asset_graph.assets.network_graph_projection as graph
    import backend.workers.runtime as runtime
    import backend.workers.tabular_property_index as worker

    parent, child = _waiting(db_session, project)
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, child.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(worker, "progress_session", session_factory)
    real_enqueue = graph.enqueue_network_projection_recompute

    def fail(*args, **kwargs):
        raise RuntimeError("enqueue unavailable")

    monkeypatch.setattr(graph, "enqueue_network_projection_recompute", fail)
    with pytest.raises(RuntimeError, match="enqueue unavailable"):
        execute_property_index_run(run_id=child.id, lease=_Lease(), lease_token=claim.lease_token)
    db_session.rollback()
    db_session.expire_all()
    assert child.status != "completed"
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "waiting"
    assert db_session.exec(select(AssetGraphExecution)).all() == []
    monkeypatch.setattr(graph, "enqueue_network_projection_recompute", real_enqueue)
    execute_property_index_run(run_id=child.id, lease=_Lease(), lease_token=claim.lease_token)
    db_session.expire_all()
    assert child.status == "completed"
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "enqueued"


def test_unmarked_history_and_no_child_do_not_wait(db_session, project, offers):
    parent, _ = _graph_run(db_session, project)
    child = schedule_property_index_run(db_session, materialization_run=parent, rows_total=0)
    child.status = "failed"
    db_session.add(child)
    row = enqueue_network_projection_recompute(db_session, project=project, source="historical")
    db_session.commit()
    assert has_due_retry_rows(db_session, now=_after_write_window())
    assert next_retry_rows(db_session, now=_after_write_window(), limit=10) == [row]
    count = len(offers)
    release_property_index_graph_refresh(db_session, child)
    db_session.commit()
    assert len(offers) == count
    newer, _ = _graph_run(db_session, project)
    defer_or_enqueue_graph_refresh(db_session, newer)
    db_session.commit()
    assert GRAPH_REFRESH_OPTION not in newer.execution_options
    # The newer refresh coalesces into the queued rebuild, which no child holds.
    assert next_retry_rows(db_session, now=_after_write_window(), limit=10) == [row]


def test_new_successful_parent_supersedes_failed_child_dependency(db_session, project, offers):
    prior, child = _waiting(db_session, project)
    child.status = "cancelled"
    db_session.add(child)
    successor = TabularOntologyMaterializationRun(
        tenant_id=prior.tenant_id,
        project_id=prior.project_id,
        mapping_id=prior.mapping_id,
        datatable_id=prior.datatable_id,
        schema_fingerprint=prior.schema_fingerprint,
        status="completed",
    )
    db_session.add(successor)
    db_session.flush()
    defer_or_enqueue_graph_refresh(db_session, successor)
    db_session.commit()
    assert prior.execution_options[GRAPH_REFRESH_OPTION] == {
        "child_run_id": str(child.id),
        "state": "superseded",
        "superseded_by": str(successor.id),
    }
    assert has_due_retry_rows(db_session, now=_after_write_window())
    count = len(offers)
    release_property_index_graph_refresh(db_session, child)
    db_session.commit()
    assert len(offers) == count


def test_operational_marker_does_not_change_unchanged_admission():
    options = {"include_inferred_relationships": False, "unknown_policy": "keep"}
    assert semantic_materialization_options(options) == semantic_materialization_options(
        {
            **options,
            GRAPH_REFRESH_OPTION: {"child_run_id": str(uuid.uuid4()), "state": "waiting"},
        }
    )


def test_parent_closeout_keeps_audit_and_defers_only_its_graph(
    db_session,
    session_factory,
    project,
    offers,
    monkeypatch,
):
    from contextlib import nullcontext

    import backend.core.runtime as run_runtime
    import backend.modules.ontology.projection.runner as projection_runner
    import backend.modules.ontology.tabular_mapping.graph_refresh_dependency as dependencies
    import backend.workers.runtime as runtime
    import backend.workers.tabular_materialization as worker
    from backend.core.ops import drain_lease
    from backend.models.events.domain_events import DomainEvent
    from backend.modules.events import build_domain_event, publish_and_persist
    from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run

    parent = _queued_run(db_session, project)
    child_offers = []
    fenced = []
    real_fence = run_runtime.lock_run_for_commit
    real_decide = dependencies.defer_or_enqueue_graph_refresh

    def fence(session, kind, run_id, token):
        real_fence(session, kind, run_id, token)
        fenced.append(run_id)

    def decide(session, finished_parent):
        assert finished_parent.id in fenced
        return real_decide(session, finished_parent)

    monkeypatch.setattr(run_runtime, "lock_run_for_commit", fence)
    monkeypatch.setattr(dependencies, "defer_or_enqueue_graph_refresh", decide)

    def project_rows(session, *, existing_run, deferred_terminal_state, **kwargs):
        schedule_property_index_run(session, materialization_run=existing_run, rows_total=0)
        publish_and_persist(
            session,
            build_domain_event(
                "ontology.tabular.materialized",
                asset_kind="datatable",
                asset_id=existing_run.datatable_id,
                project_id=existing_run.project_id,
                payload={"run_id": str(existing_run.id)},
            ),
        )
        existing_run.row_count = 17
        deferred_terminal_state.record("completed")
        return existing_run

    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *a, **k: nullcontext())
    monkeypatch.setattr(projection_runner, "run_tabular_mapping_projection", project_rows)
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.property_index_runs.dispatch_property_index_run",
        lambda **kw: child_offers.append(kw),
    )
    worker.run_tabular_materialization_actor.fn(str(parent.id))
    db_session.expire_all()
    assert parent.status == "completed" and parent.row_count == 17
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "waiting"
    assert len(child_offers) == 1 and offers == []
    assert db_session.exec(select(AssetGraphExecution)).all() == []
    events = db_session.exec(
        select(DomainEvent).where(
            DomainEvent.verb == "ontology.tabular.materialized",
            DomainEvent.project_id == parent.project_id,
            DomainEvent.asset_id == parent.datatable_id,
        )
    ).all()
    assert len(events) == 1 and events[0].payload["run_id"] == str(parent.id)


@pytest.mark.parametrize("field", ["tenant_id", "project_id", "project_branch_id", "mapping_id"])
def test_child_release_rejects_cross_scope(db_session, project, offers, field):
    parent, child = _waiting(db_session, project)
    setattr(child, field, uuid.uuid4())
    with db_session.no_autoflush, pytest.raises(ValueError, match="inconsistent scope"):
        release_property_index_graph_refresh(db_session, child)
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "waiting"
    assert offers == []
    db_session.rollback()


def test_queue_gate_does_not_block_other_projects_or_branches(db_session, project, offers):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch
    from backend.models.projects.projects import Project

    _waiting(db_session, project)
    foreign = Project(tenant_id=project.tenant_id, owner_id=project.owner_id, name="Other graph")
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Other branch")
    db_session.add_all([foreign, branch])
    db_session.flush()
    other_project = enqueue_network_projection_recompute(
        db_session, project=foreign, source="other"
    )
    db_session.flush()
    other_project_id = other_project.id
    with selected_branch_scope(branch.id):
        other_branch = enqueue_network_projection_recompute(
            db_session, project=project, source="other"
        )
        db_session.flush()
        other_branch_id = other_branch.id
    blocked = enqueue_network_projection_recompute(
        db_session, project=project, source="reader", reader_poll=True
    )
    db_session.commit()
    # Global dispatcher queries must preserve the same exact dependency scope.
    with db_session.no_autoflush:
        from backend.modules.ontology.tabular_mapping.graph_refresh_dependency import (
            graph_refresh_dependencies_ready,
        )

        stmt = (
            select(AssetGraphExecution.id)
            .where(graph_refresh_dependencies_ready())
            .execution_options(include_all_project_branches=True)
        )
        ids = set(db_session.exec(stmt).all())
    assert other_project_id in ids and other_branch_id in ids and blocked.id not in ids


def test_child_cannot_release_before_its_success(db_session, project, offers):
    parent, child = _waiting(db_session, project)
    with pytest.raises(ValueError, match="not ready"):
        release_property_index_graph_refresh(db_session, child)
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "waiting"
    assert offers == []


def test_parent_sees_already_completed_child_despite_cached_object(db_session, project, offers):
    from sqlalchemy import text

    parent, _ = _graph_run(db_session, project)
    child = schedule_property_index_run(db_session, materialization_run=parent, rows_total=0)
    db_session.commit()
    assert child.status == "queued"
    db_session.execute(
        text("UPDATE tabular_ontology_property_index_runs SET status='completed' WHERE id=:id"),
        {"id": child.id},
    )
    assert child.status == "queued"  # deliberately stale identity-map object
    defer_or_enqueue_graph_refresh(db_session, parent)
    db_session.commit()
    assert parent.execution_options[GRAPH_REFRESH_OPTION]["state"] == "enqueued"
    assert has_due_retry_rows(db_session, now=_after_write_window())
