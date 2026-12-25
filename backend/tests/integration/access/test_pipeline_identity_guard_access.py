"""Denied prediction snapshots must stop the pipeline before mapping changes."""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.modules.managed_pipelines import identity_guard, model_runtime
from backend.tests.integration.ontology.test_pipeline_identity_guard import GUARD, seed
from backend.tests.support.branch_worker import branch_worker_scope

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("source", "error_type"),
    [
        ("governor", CompleteCopyRefused),
        ("governor", PermissionError),
        ("reader", CompleteCopyRefused),
    ],
)
def test_prediction_handoff_reports_denied_snapshot_without_replacing_mapping(
    db_session, project, monkeypatch, source, error_type
):
    table, mapping, _ = seed(db_session, project)
    run = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id,
        output_datatable_id=table.id,
        status="succeeded",
        phase="complete",
        progress={},
        reserved_cost_microusd=0,
        accrued_cost_microusd=0,
        provider_state={"prediction_transaction_id": str(table.live_transaction_id)},
    )
    node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        node_key="predict",
        node_type="model_predict",
        output_assets=[
            {
                "asset_kind": "model_run",
                "asset_id": str(run.id),
                "output_mapping_template_id": str(mapping.id),
                "identity_guard": GUARD,
            }
        ],
    )

    def refuse(*_args, **_kwargs):
        raise error_type("restricted snapshot")

    if source == "governor":
        monkeypatch.setattr(ReadGovernor, "for_complete_copy", refuse)
    else:
        monkeypatch.setattr(identity_guard, "read_rows", refuse)
    monkeypatch.setattr(model_runtime, "_model_run", lambda *_: run)
    monkeypatch.setattr(
        model_runtime,
        "ensure_prediction_mapping",
        lambda *args, **kwargs: pytest.fail("A denied snapshot must not replace the mapping"),
    )
    with branch_worker_scope(db_session):
        assert model_runtime.reconcile_model_predict_node(
            db_session, node, datetime.now(timezone.utc)
        )
        # This transient node has no persisted run/definition parents.
        db_session.expunge(node)
    assert node.status == "failed"
    assert "complete table access" in node.error_samples[0]["message"]
