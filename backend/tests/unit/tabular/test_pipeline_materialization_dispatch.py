"""The pipeline worker offers children only after commit."""

import uuid
from contextlib import contextmanager, nullcontext

import pytest

from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.runs import execution
from backend.modules.ontology.projection import materialization_run_kind
from backend.modules.ontology.projection.async_runs import POST_COMMIT_MATERIALIZATION_DISPATCHES
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.unit.pipelines.test_managed_pipeline_worker_preflight import _run, _Session
from backend.workers import managed_pipelines as worker


@pytest.mark.parametrize("commit_fails", [False, True])
def test_children_are_offered_after_pipeline_commit(monkeypatch, commit_fails):
    project = Project(id=uuid.uuid4(), owner_id=uuid.uuid4(), name="Dispatch")
    run = _run(status="running")
    run.project_id = project.id
    session = _Session(run=run, project=project)
    child_id, branch_id = uuid.uuid4(), uuid.uuid4()
    offered = []

    def advance(actual_session, **kwargs):
        assert actual_session is session
        session.info[POST_COMMIT_MATERIALIZATION_DISPATCHES] = {(child_id, branch_id)}
        return run

    def commit():
        if commit_fails:
            raise RuntimeError("Commit unavailable")
        session.commits += 1

    def dispatch(**kwargs):
        assert session.commits == 1
        offered.append(kwargs)

    monkeypatch.setattr(execution, "advance_pipeline_run", advance)
    monkeypatch.setattr(session, "commit", commit)
    monkeypatch.setattr(materialization_run_kind, "dispatch_materialization_run", dispatch)

    @contextmanager
    def execution_session(_run_id):
        yield session

    monkeypatch.setattr(
        "backend.workers.pipeline_session.pipeline_execution_session", execution_session
    )
    monkeypatch.setattr(worker, "_skip_obsolete_run", lambda _: False)
    monkeypatch.setattr(worker, "_refresh_settings", lambda: None)
    monkeypatch.setattr(worker, "hold_drain_lease", lambda *a, **k: nullcontext())
    monkeypatch.setattr(worker._runtime, "get_session", lambda: session)
    monkeypatch.setattr(worker, "_mark_run_failed_after_worker_exception", lambda *a, **k: None)
    if commit_fails:
        with pytest.raises(RuntimeError, match="Commit unavailable"):
            worker.advance_managed_pipeline_run.fn(str(run.id))
    else:
        worker.advance_managed_pipeline_run.fn(str(run.id))
    assert offered == (
        [] if commit_fails else [{"run_id": child_id, "project_branch_id": branch_id}]
    )
    if not commit_fails:
        assert POST_COMMIT_MATERIALIZATION_DISPATCHES not in session.info


@pytest.mark.parametrize("failure", ["disabled_stream", "worker_exception"])
def test_worker_terminal_paths_cancel_their_owned_ontology_child(
    db_session, project, monkeypatch, failure
):
    from backend.models.pipelines.definitions import ManagedPipelineTrigger
    from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
    from backend.modules.managed_pipelines.ontology.readiness import (
        advance_mapping_request,
        mapping_request,
    )
    from backend.tests.unit.ontology.test_pipeline_ontology_readiness import _pipeline, _source_mapping

    with branch_worker_scope(db_session):
        table, mapping = _source_mapping(db_session, project)
        run = _pipeline(db_session, project)
        evidence = mapping_request(
            db_session, run=run, table=table, mapping=mapping, node_key="publish", metadata={}
        )
        receipt = advance_mapping_request(db_session, run=run, evidence=evidence)
        run.output_assets = [receipt]
        db_session.add(run)
        if failure == "disabled_stream":
            trigger = ManagedPipelineTrigger(
                tenant_id=project.tenant_id,
                project_id=project.id,
                definition_id=run.definition_id,
                trigger_key=str(uuid.uuid4()),
                trigger_type="stream",
                display_name="Paused",
                enabled=False,
            )
            db_session.add(trigger)
            db_session.flush()
            run.trigger_id = trigger.id
            run.trigger_reason = "stream"
            db_session.add(run)
            db_session.flush()
            monkeypatch.setattr(worker._runtime, "get_session", lambda: nullcontext(db_session))
            monkeypatch.setattr(worker, "set_run_cancel_flag", lambda _: None)
            assert worker._skip_obsolete_run(run.id)
        else:
            worker._mark_run_failed_after_worker_exception(
                db_session, run_id=run.id, exc=RuntimeError("Worker died")
            )
            db_session.flush()
        child = db_session.get(TabularOntologyMaterializationRun, uuid.UUID(receipt["asset_id"]))
        assert child.cancel_requested_at is not None
