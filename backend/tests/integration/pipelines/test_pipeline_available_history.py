"""Unsigned history retains controls without concealing fresh authorized results."""

import json

import pytest

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines import ManagedPipelineRun
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_node_inputs
from backend.tests.support.pipeline_writebacks import (
    _persist_notification_run,
    seal_pipeline_fixture_output,
)

pytestmark = pytest.mark.integration


def test_unsigned_pipeline_history_keeps_controls_and_preserves_original_bytes(
    db_session, project, admin_client, monkeypatch
):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        old = _persist_notification_run(db_session, project, config={})
        old.counts = {"rows": 123, "diagnostic": "unsigned-secret"}
        old.output_assets = [{"asset_kind": "primitive_asset_bundle", "rows": ["unsigned-secret"]}]
        old.error_samples = [{"message": "unsigned-secret"}]
        old.skipped_reason = "unsigned-secret"
        old.input_fingerprints = {"input": "unsigned-secret"}
        run = db_session.get(ManagedPipelineRun, old.run_id)
        run.aggregate_counts = {"secret": "unsigned-secret"}
        run.terminal_error_summary = "unsigned-secret"
        run.input_fingerprints = {"input": "unsigned-secret"}
        run.output_assets = list(old.output_assets)
        run.service_identity = "unsigned-secret"
        db_session.add_all([run, old])
        db_session.commit()
        db_session.refresh(old)
        db_session.refresh(run)
        original = old.model_dump(mode="json"), run.model_dump(mode="json")
        fresh = _persist_notification_run(db_session, project, config={})
        seal_node_inputs(
            db_session,
            project=project,
            definition_node=ExecutionNode(
                node_key=fresh.node_key,
                node_type=fresh.node_type,
                config={},
                dependencies=[],
                enabled=True,
            ),
            run_node=fresh,
            run_nodes={fresh.node_key: fresh},
        )
        fresh.counts = {"rows": 42}
        fresh.output_assets = [{"asset_kind": "primitive_asset_bundle", "rows": ["fresh-result"]}]
        seal_pipeline_fixture_output(db_session, project, fresh)
        db_session.commit()
        old_id, fresh_id = str(old.run_id), str(fresh.run_id)

    prefix = f"/api/admin/pipelines/runs/{old_id}"
    assert admin_client.get(prefix).status_code == 403
    listed = admin_client.get("/api/admin/pipelines/runs", params={"project_id": str(project.id)})
    assert listed.status_code == 200, listed.text
    assert "unsigned-secret" not in listed.text
    by_id = {row["id"]: row for row in listed.json()}
    assert set(by_id) == {old_id, fresh_id}
    withheld, available = by_id[old_id], by_id[fresh_id]
    assert withheld["content_withheld"] is True
    assert withheld["status"] == "running"
    assert withheld["output_assets"] == withheld["nodes"][0]["output_assets"] == []
    assert withheld["aggregate_counts"] == withheld["nodes"][0]["counts"] == {}
    assert withheld["input_fingerprints"] == withheld["nodes"][0]["input_fingerprints"] == {}
    assert withheld["service_identity"] is None
    # Where the run failed stays visible; what its error quoted does not.
    assert withheld["terminal_error_summary"] == (
        "Step nightly_alert running. "
        "Its error details are withheld because the run saved content you cannot read."
    )
    assert withheld["content_withheld_reason"] == "inputs_not_readable"
    assert withheld["nodes"][0]["content_withheld_reason"] == "inputs_not_readable"
    assert withheld["nodes"][0]["error_samples"] == []
    assert withheld["nodes"][0]["skipped_reason"] is None
    assert available["content_withheld"] is False
    assert available["nodes"][0]["counts"] == {"rows": 42}
    assert available["nodes"][0]["output_assets"][0]["rows"] == ["fresh-result"]
    controls = admin_client.get(prefix, params={"include_unavailable": "true"})
    assert controls.status_code == 200 and controls.json() == withheld
    assert admin_client.get(prefix + "/events").status_code == 403
    assert admin_client.get(prefix + "/nodes/nightly_alert/outputs/0/download").status_code == 403

    flags, queued = [], []
    monkeypatch.setattr(
        "backend.api.managed_pipelines.run_live_controls.set_run_cancel_flag", flags.append
    )
    monkeypatch.setattr(
        "backend.api.managed_pipelines.run_live_controls.enqueue_managed_pipeline_advance",
        lambda **kwargs: queued.append(kwargs),
    )
    cancelled = admin_client.post(prefix + "/cancel")
    assert cancelled.status_code == 202, cancelled.text
    assert list(map(str, flags)) == [old_id]
    assert str(queued[0]["run_id"]) == old_id
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        db_session.refresh(old)
        db_session.refresh(run)
        assert (old.model_dump(mode="json"), run.model_dump(mode="json")) == original
    assert "unsigned-secret" in json.dumps(original)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        run.status = "failed"
        db_session.add(run)
        db_session.commit()
    monkeypatch.setattr(
        "backend.api.managed_pipelines.run_live_controls.is_run_cancel_requested", lambda _id: False
    )
    stream = admin_client.get(prefix + "/stream")
    assert stream.status_code == 200, stream.text
    assert '"content_withheld":true' in stream.text.replace(" ", "")
    assert "event: terminal" in stream.text
    assert "unsigned-secret" not in stream.text
