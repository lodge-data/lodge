from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from backend.models.pipelines import ManagedPipelineRunNode, ManagedPipelineRunStatus
from backend.modules.managed_pipelines.runs.state import (
    mark_node_running,
    mark_node_succeeded,
    reset_node_for_retry,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 8, 15, tzinfo=timezone.utc)


def test_run_state_transitions_keep_every_retry_error() -> None:
    node = ManagedPipelineRunNode(
        tenant_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key="step",
        node_type="transform_run",
        status=ManagedPipelineRunStatus.PENDING.value,
        error_samples=[{"message": f"previous-{index}"} for index in range(5)],
    )

    mark_node_running(node, NOW)
    assert node.status == ManagedPipelineRunStatus.RUNNING.value
    assert node.started_at == NOW

    reset_node_for_retry(node, message="retry me")
    assert node.status == ManagedPipelineRunStatus.PENDING.value
    assert node.started_at is None
    assert node.completed_at is None
    assert [sample["message"] for sample in node.error_samples] == [
        "previous-0",
        "previous-1",
        "previous-2",
        "previous-3",
        "previous-4",
        "retry me",
    ]

    mark_node_succeeded(
        node,
        now=NOW,
        counts={"rows": 2},
        output_assets=[{"asset_kind": "datatable", "asset_id": "dt"}],
    )
    assert node.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert node.completed_at == NOW
    assert node.counts == {"rows": 2}
    assert node.output_assets == [{"asset_kind": "datatable", "asset_id": "dt"}]
