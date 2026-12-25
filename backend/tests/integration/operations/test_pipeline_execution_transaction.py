"""Worker advances seal their own writes without crossing a connection boundary."""

import uuid
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal, principal_scope
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.knowledge.entities import Entity
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.runs import execution, node_dispatch
from backend.modules.managed_pipelines.runtime.snapshot_access import require_output_snapshot
from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_node_outputs
from backend.modules.permissions.data_access.record_admission import (
    UngovernedSession,
    assert_governed,
)
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.guest_access import define_dimension, restrict_entity
from backend.workers import managed_pipelines as worker
from backend.workers.pipeline_session import pipeline_execution_session

pytestmark = pytest.mark.integration


@pytest.fixture
def runtime_sessions(owner_engine, engine, monkeypatch, redis_client):
    active_control_sessions = set()

    @contextmanager
    def factory():
        principal = get_access_principal()
        with Session(engine if principal is not None else owner_engine) as session:
            if principal is None:
                active_control_sessions.add(id(session))
            try:
                yield session
            finally:
                active_control_sessions.discard(id(session))

    monkeypatch.setattr(worker._runtime, "get_session", factory)
    monkeypatch.setattr("backend.core.jobs.cancel_flag.get_redis", lambda: redis_client)
    return active_control_sessions


@pytest.fixture(autouse=True)
def _remove_pipeline_edges(owner_engine, access_fixture):
    yield
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM asset_edges WHERE created_by=:actor"),
            {"actor": access_fixture.principal.principal_id},
        )


def _run(owner_engine, fixture, *, sources=None, nodes=1):
    with Session(owner_engine) as session:
        definition = ManagedPipelineDefinition(
            tenant_id=fixture.tenant,
            project_id=fixture.project,
            owner_id=uuid.UUID(fixture.principal.principal_id),
            name="Transactional output " + uuid.uuid4().hex,
        )
        session.add(definition)
        session.flush()
        run = ManagedPipelineRun(
            tenant_id=fixture.tenant,
            project_id=fixture.project,
            definition_id=definition.id,
            definition_version=1,
            run_key=uuid.uuid4().hex,
            trigger_reason="manual",
            status="running",
            actor_id=definition.owner_id,
        )
        session.add(run)
        session.flush()
        for index in range(nodes):
            session.add(
                ManagedPipelineNode(
                    tenant_id=fixture.tenant,
                    project_id=fixture.project,
                    definition_id=definition.id,
                    node_key=f"produce{index}",
                    node_type="notification",
                    display_name="Produce",
                    config={"static_input_assets": sources or []},
                    dependencies=[],
                )
            )
        session.flush()
        for index in range(nodes):
            session.add(
                ManagedPipelineRunNode(
                    tenant_id=fixture.tenant,
                    project_id=fixture.project,
                    definition_id=definition.id,
                    run_id=run.id,
                    node_key=f"produce{index}",
                    node_type="notification",
                    status="pending",
                )
            )
        session.commit()
        return run.id


def _produce(session, *, project, definition_node, run_node, run_nodes, **kwargs):
    assert_governed(session)
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Own uncommitted output",
        pg_table_name="pipeline_" + uuid.uuid4().hex,
        columns=[],
        row_count=0,
    )
    session.add(table)
    session.flush()
    session.execute(text("SELECT id FROM data_tables WHERE id=:id FOR UPDATE"), {"id": table.id})
    run_node.status = "succeeded"
    run_node.output_assets = [{"asset_kind": "datatable", "asset_id": str(table.id)}]
    seal_node_outputs(
        session,
        project=project,
        definition_node=definition_node,
        run_node=run_node,
        run_nodes=run_nodes,
    )


def test_worker_seals_self_locked_output_in_one_governed_transaction(
    owner_engine, access_fixture, runtime_sessions, monkeypatch, redis_client
):
    run_id = _run(owner_engine, access_fixture)
    seen = []

    def produce(session, **kwargs):
        seen.append(session.scalar(text("SELECT pg_backend_pid()")))
        assert not runtime_sessions
        assert get_access_principal() == access_fixture.principal
        _produce(session, **kwargs)

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", produce)
    monkeypatch.setattr(worker, "_refresh_settings", lambda: None)
    monkeypatch.setattr(worker, "hold_drain_lease", lambda *a, **k: nullcontext())
    worker.advance_managed_pipeline_run.fn(str(run_id))
    assert len(seen) == 1
    assert get_access_principal() is None and get_tenant_id() is None
    with pipeline_execution_session(run_id) as session:
        node = session.query(ManagedPipelineRunNode).filter_by(run_id=run_id).one()
        assert node.status == "succeeded"
        receipt = require_output_snapshot(session, node, node.output_assets[0], operation="read")
        assert receipt["sources"][0]["asset_kind"] == "datatable"


def test_rejected_snapshot_rolls_back_all_node_output_writes(
    owner_engine, access_fixture, runtime_sessions, monkeypatch, redis_client
):
    with Session(owner_engine) as owner:
        project = owner.get(Project, access_fixture.project)
        source = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name="Restricted source",
        )
        owner.add(source)
        owner.flush()
        # These helpers perform fixture governance on the same owner transaction.
        defined = define_dimension(owner, project, "restricted", ["allowed"])
        restrict_entity(owner, defined, source.id, "allowed")
        owner.execute(text("SET ROLE NONE"))
        owner.commit()
        source_id = source.id
    run_id = _run(
        owner_engine, access_fixture, sources=[{"asset_kind": "entity", "asset_id": str(source_id)}]
    )
    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", _produce)
    with pipeline_execution_session(run_id) as session:
        run = execution.advance_pipeline_run(
            session, project=session.get(Project, access_fixture.project), run_id=run_id
        )
        session.commit()
        assert run.status == "failed"
        node = session.query(ManagedPipelineRunNode).filter_by(run_id=run_id).one()
        assert node.status == "failed" and node.output_assets == []
        assert session.query(DataTable).filter_by(project_id=access_fixture.project).count() == 0
    assert get_access_principal() is None and get_tenant_id() is None


def test_disconnected_node_aborts_advance_before_other_nodes_and_releases_transaction(
    owner_engine, access_fixture, runtime_sessions, monkeypatch, redis_client
):
    run_id = _run(owner_engine, access_fixture, nodes=2)
    called = []

    def disconnect(session, **kwargs):
        called.append(kwargs["run_node"].node_key)
        pid = session.scalar(text("SELECT pg_backend_pid()"))
        with owner_engine.begin() as control:
            assert control.scalar(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
        session.execute(text("SELECT 1"))

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", disconnect)
    with pytest.raises(OperationalError) as disconnected:
        with pipeline_execution_session(run_id) as session:
            execution.advance_pipeline_run(
                session, project=session.get(Project, access_fixture.project), run_id=run_id
            )
    assert disconnected.value.connection_invalidated
    assert len(called) == 1
    assert get_access_principal() is None and get_tenant_id() is None
    with pipeline_execution_session(run_id) as recovered:
        assert_governed(recovered)
        nodes = recovered.query(ManagedPipelineRunNode).filter_by(run_id=run_id).all()
        assert all(node.status == "pending" and node.attempt_count == 0 for node in nodes)


def test_owner_connection_cannot_advance_even_with_actor_stamped(owner_engine, access_fixture):
    run_id = _run(owner_engine, access_fixture)
    with Session(owner_engine) as owner, principal_scope(access_fixture.principal):
        with pytest.raises(UngovernedSession):
            execution.advance_pipeline_run(
                owner, project=owner.get(Project, access_fixture.project), run_id=run_id
            )


def test_disabled_actor_blocks_before_opening_an_execution_transaction(
    owner_engine, access_fixture, runtime_sessions
):
    run_id = _run(owner_engine, access_fixture)
    with owner_engine.begin() as owner:
        owner.execute(
            text("UPDATE users SET is_active=false WHERE id=:id"),
            {"id": access_fixture.principal.principal_id},
        )
    with pipeline_execution_session(run_id) as unavailable:
        assert unavailable is None
    assert get_access_principal() is None and get_tenant_id() is None
    with Session(owner_engine) as owner:
        assert owner.get(ManagedPipelineRun, run_id).status == "blocked"


def test_queued_tenant_cannot_be_swapped_before_actor_resolution(
    owner_engine, access_fixture, runtime_sessions
):
    run_id = _run(owner_engine, access_fixture)
    with tenant_scope(uuid.uuid4()):
        with pytest.raises(PermissionError, match="tenant does not match"):
            with pipeline_execution_session(run_id):
                pytest.fail("A mismatched tenant opened an execution session")
    assert get_access_principal() is None and get_tenant_id() is None


def _advance(run_id, project_id):
    with pipeline_execution_session(run_id) as session:
        run = execution.advance_pipeline_run(
            session, project=session.get(Project, project_id), run_id=run_id
        )
        session.commit()
        node = session.query(ManagedPipelineRunNode).filter_by(run_id=run_id).one()
        # Plain values: the rows detach when the execution session closes.
        return SimpleNamespace(status=run.status), SimpleNamespace(
            status=node.status, counts=dict(node.counts or {}), attempt_count=node.attempt_count
        )


def test_a_step_that_loses_a_lock_race_waits_and_runs_again_instead_of_failing(
    owner_engine, access_fixture, runtime_sessions, monkeypatch, redis_client
):
    from backend.modules.managed_pipelines.runs.streaming import (
        LOCK_WAIT_PHASE,
        WAITING_RECHECK_SECONDS,
    )

    run_id = _run(owner_engine, access_fixture)
    advances: list[dict] = []
    monkeypatch.setattr(
        worker, "enqueue_managed_pipeline_advance", lambda **kw: advances.append(kw)
    )

    # A lock only this step takes, so the run's own bookkeeping never queues
    # behind the other writer.
    lock_key = uuid.uuid4().int >> 65

    def take_contended_lock(session, *, run_node, **_kwargs):
        session.execute(text("SET LOCAL lock_timeout = '10ms'"))
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
        run_node.status = "succeeded"

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", take_contended_lock)
    writer = owner_engine.connect()
    writer.begin()
    writer.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
    try:
        run, node = _advance(run_id, access_fixture.project)
        assert run.status == "running"
        assert (node.status, node.counts["phase"]) == ("pending", LOCK_WAIT_PHASE)
        assert node.attempt_count == 0
        # The server's reason only, never the statement and its values.
        assert "LockNotAvailable" in node.counts["detail"]
        assert "SELECT" not in node.counts["detail"]
    finally:
        writer.close()
    assert [message["delay_seconds"] for message in advances] == [WAITING_RECHECK_SECONDS]

    run, node = _advance(run_id, access_fixture.project)
    assert node.status == "succeeded"
    assert run.status != "failed"


def test_a_step_blocked_by_the_access_fence_waits_and_runs_again_instead_of_failing(
    owner_engine, access_fixture, runtime_sessions, monkeypatch, redis_client
):
    """An unleased inline build refuses to wait on the access fence; the step waits instead."""
    from backend.modules.managed_pipelines.runs.streaming import (
        LOCK_WAIT_PHASE,
        WAITING_RECHECK_SECONDS,
    )
    from backend.modules.ontology.tabular_mapping.materialization import input_writes

    run_id = _run(owner_engine, access_fixture)
    advances: list[dict] = []
    monkeypatch.setattr(
        worker, "enqueue_managed_pipeline_advance", lambda **kw: advances.append(kw)
    )

    def build_mapping_inline(session, *, run_node, **_kwargs):
        input_writes._fence_project_inputs(session, access_fixture.project, "*", leased=False)
        run_node.status = "succeeded"

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", build_mapping_inline)
    access_check = owner_engine.connect()
    access_check.begin()
    access_check.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:p AS text),1963))"),
        {"p": str(access_fixture.project)},
    )
    try:
        run, node = _advance(run_id, access_fixture.project)
        assert run.status == "running"
        assert (node.status, node.counts["phase"]) == ("pending", LOCK_WAIT_PHASE)
        assert node.attempt_count == 0
        assert "MaterializationInputContended" in node.counts["detail"]
    finally:
        access_check.close()
    assert [message["delay_seconds"] for message in advances] == [WAITING_RECHECK_SECONDS]

    run, node = _advance(run_id, access_fixture.project)
    assert node.status == "succeeded"
    assert run.status != "failed"
