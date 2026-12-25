"""Strict run detail keeps failed steps visible without unverified row content."""

from datetime import datetime, timezone

import pytest

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines import ManagedPipelineRun
from backend.modules.managed_pipelines.events.service import emit_node_diff_events, emit_run_event
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runs import node_dispatch, node_transaction
from backend.modules.managed_pipelines.runs import state as run_state
from backend.modules.managed_pipelines.runs.finalization import finalize_run
from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_node_inputs
from backend.tests.support.pipeline_writebacks import _persist_notification_run

pytestmark = pytest.mark.integration

ROW_CONTENT = "row value 555-01-0001 is not a date"


def _definition_node(run_node) -> ExecutionNode:
    return ExecutionNode(
        node_key=run_node.node_key,
        node_type=run_node.node_type,
        config={},
        dependencies=[],
        enabled=True,
    )


def _fail_step(db_session, project, run_node, monkeypatch, *, keep_receipt: bool) -> None:
    """Fail one step the way the engine does: dispatch in a savepoint, then record."""

    def seal(session) -> None:
        seal_node_inputs(
            session,
            project=project,
            definition_node=_definition_node(run_node),
            run_node=run_node,
            run_nodes={run_node.node_key: run_node},
        )

    if keep_receipt:
        # A resumed step whose receipt committed with an earlier attempt.
        seal(db_session)
        db_session.commit()

    def dispatch(session, **_kwargs):
        seal(session)
        raise RuntimeError(ROW_CONTENT)

    monkeypatch.setattr(node_dispatch, "_dispatch_ready_node", dispatch)
    run_node.attempt_count += 1
    with pytest.raises(RuntimeError):
        node_transaction._dispatch_isolated(db_session, run_node=run_node)
    message = f"unexpected node execution error: RuntimeError: {ROW_CONTENT}"
    run_state.mark_node_failed(
        run_node,
        now=datetime.now(timezone.utc),
        message=message,
        exc=None,
        kind="RuntimeError",
        where=f"node_key={run_node.node_key}",
    )
    db_session.add(run_node)
    run = db_session.get(ManagedPipelineRun, run_node.run_id)
    finalize_run(
        db_session,
        run,
        {run_node.node_key: _definition_node(run_node)},
        now=run_node.completed_at,
    )
    db_session.commit()


@pytest.fixture
def owner_scope(project):
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        yield


def test_failed_new_run_detail_keeps_status_and_withholds_unverified_samples(
    db_session, project, admin_client, monkeypatch, owner_scope
):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    run_node = _persist_notification_run(db_session, project, config={})
    _fail_step(db_session, project, run_node, monkeypatch, keep_receipt=False)
    run_id = run_node.run_id

    response = admin_client.get(f"/api/admin/pipelines/runs/{run_id}")

    assert response.status_code == 200, response.text
    assert ROW_CONTENT not in response.text
    body = response.json()
    assert body["status"] == "failed"
    assert body["content_withheld"] is False
    assert body["terminal_error_summary"] == (
        "Step nightly_alert failed. Its error details are withheld "
        "because the step's inputs were not verified."
    )
    (node,) = body["nodes"]
    assert node["status"] == "failed"
    assert node["attempt_count"] == 1
    assert node["error_samples"] == []
    assert node["counts"] == {} and node["input_fingerprints"] == {}
    assert node["content_withheld_reason"] == "inputs_not_verified"
    assert body["aggregate_counts"]["nodes_failed"] == 1
    # The stored diagnostics are untouched; only the response withholds them.
    db_session.refresh(run_node)
    assert ROW_CONTENT in run_node.error_samples[0]["message"]


def test_failed_step_with_input_receipt_still_shows_samples(
    db_session, project, admin_client, monkeypatch, owner_scope
):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    run_node = _persist_notification_run(db_session, project, config={})
    _fail_step(db_session, project, run_node, monkeypatch, keep_receipt=True)

    response = admin_client.get(f"/api/admin/pipelines/runs/{run_node.run_id}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "failed"
    assert ROW_CONTENT in body["terminal_error_summary"]
    (node,) = body["nodes"]
    assert node["content_withheld_reason"] is None
    assert ROW_CONTENT in node["error_samples"][0]["message"]
    assert node["error_samples"][0]["kind"] == "RuntimeError"


@pytest.mark.parametrize("keep_receipt", [False, True])
def test_test_report_respects_input_verification(
    db_session, project, admin_client, monkeypatch, owner_scope, keep_receipt
):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    run_node = _persist_notification_run(db_session, project, config={})
    _fail_step(db_session, project, run_node, monkeypatch, keep_receipt=keep_receipt)
    run = db_session.get(ManagedPipelineRun, run_node.run_id)
    child_error = f"Materialization: {ROW_CONTENT}"
    run.terminal_error_summary = child_error
    unverified_output = {
        "asset_kind": "tabular_ontology_materialization_run",
        "node_key": run_node.node_key,
        "status": "failed",
        "reason": child_error,
    }
    run_node.output_assets = [unverified_output]
    run.output_assets = [unverified_output]
    run.input_fingerprints = {"test_fixture": {"rows": [ROW_CONTENT]}}
    run.aggregate_counts = {
        **run.aggregate_counts,
        "ontology_failure": child_error,
        "stream_terminal_reason": child_error,
        "test_report": {
            "passed": False,
            "results": [{"node_key": run_node.node_key, "actual": ROW_CONTENT}],
            "node_failures": [{"node_key": run_node.node_key, "message": ROW_CONTENT}],
        },
    }
    db_session.add(run_node)
    db_session.add(run)
    emit_run_event(
        db_session,
        run,
        kind="run.failed",
        payload={"aggregate_counts": run.aggregate_counts, "terminal_error_summary": child_error},
        now=datetime.now(timezone.utc),
    )
    db_session.commit()
    response = admin_client.get(f"/api/admin/pipelines/runs/{run.id}")
    events = admin_client.get(f"/api/admin/pipelines/runs/{run.id}/events")
    assert response.status_code == 200, response.text
    assert events.status_code == 200, events.text
    if keep_receipt:
        assert ROW_CONTENT in response.text
        assert ROW_CONTENT in events.text
        assert response.json()["aggregate_counts"]["test_report"]["passed"] is False
    else:
        assert ROW_CONTENT not in response.text
        assert ROW_CONTENT not in events.text
        assert "test_report" not in response.json()["aggregate_counts"]
        assert "ontology_failure" not in response.json()["aggregate_counts"]
        assert "stream_terminal_reason" not in response.json()["aggregate_counts"]
        assert response.json()["output_assets"] == []
        assert response.json()["nodes"][0]["output_assets"] == []
        assert response.json()["input_fingerprints"] == {}
        assert response.json()["content_withheld"] is True
        db_session.refresh(run)
        assert run.aggregate_counts["test_report"]["node_failures"][0]["message"] == ROW_CONTENT


def test_run_events_withhold_what_the_run_detail_withholds(
    db_session, project, admin_client, monkeypatch, owner_scope
):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    run_node = _persist_notification_run(db_session, project, config={})
    _fail_step(db_session, project, run_node, monkeypatch, keep_receipt=False)
    run = db_session.get(ManagedPipelineRun, run_node.run_id)
    # The engine records the step's transition the same way.
    emit_node_diff_events(
        db_session,
        run,
        {run_node.node_key: "running"},
        {run_node.node_key: run_node},
        now=run_node.completed_at,
    )
    db_session.commit()

    response = admin_client.get(f"/api/admin/pipelines/runs/{run_node.run_id}/events")

    assert response.status_code == 200, response.text
    assert ROW_CONTENT not in response.text
    events = response.json()
    (step_failed,) = [e for e in events if e["node_key"] == run_node.node_key]
    assert step_failed["kind"] == "node.failed"
    assert step_failed["payload"] == {
        "node_type": run_node.node_type,
        "attempt": 1,
        "content_withheld_reason": "inputs_not_verified",
    }
    (run_failed,) = [e for e in events if e["kind"] == "run.failed"]
    assert run_failed["payload"]["terminal_error_summary"] == (
        "Step nightly_alert failed. Its error details are withheld "
        "because the step's inputs were not verified."
    )


def test_run_events_keep_details_for_a_step_with_an_input_receipt(
    db_session, project, admin_client, monkeypatch, owner_scope
):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    run_node = _persist_notification_run(db_session, project, config={})
    _fail_step(db_session, project, run_node, monkeypatch, keep_receipt=True)

    response = admin_client.get(f"/api/admin/pipelines/runs/{run_node.run_id}/events")

    assert response.status_code == 200, response.text
    (run_failed,) = [e for e in response.json() if e["kind"] == "run.failed"]
    assert ROW_CONTENT in run_failed["payload"]["terminal_error_summary"]
