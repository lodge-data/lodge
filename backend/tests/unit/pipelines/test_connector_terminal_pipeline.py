"""Terminal connector failures must not turn into new pipeline attempts."""

import uuid
from unittest.mock import Mock

import pytest

from backend.models.base import utcnow
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.modules.managed_pipelines.runtime.connector_lifecycle import reconcile_connector_node


@pytest.mark.parametrize(
    ("kind", "terminal", "expected"),
    [
        ("permission_drift", True, "blocked"),
        ("auth_revoked", True, "blocked"),
        ("credentials_corrupted", True, "blocked"),
        ("config_invalid", True, "failed"),
        ("network", False, "pending"),
    ],
)
def test_connector_failure_respects_terminal_classification(kind, terminal, expected):
    project_id, connector_id, tenant_id, job_id = (uuid.uuid4() for _ in range(4))
    job = IngestionJob(
        id=job_id,
        project_id=project_id,
        tenant_id=tenant_id,
        connector_id=connector_id,
        started_by=uuid.uuid4(),
        status="failed",
        error_message="Connection needs attention",
        result_details={"error_kind": kind, "error_terminal": terminal},
    )
    node = ManagedPipelineRunNode(
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        node_key="source",
        node_type="connector_sync",
        status="running",
        attempt_count=1,
        output_assets=[
            {
                "asset_kind": "ingestion_job",
                "asset_id": str(job_id),
                "connector_id": str(connector_id),
            }
        ],
    )
    session = Mock()
    session.get.return_value = job
    assert reconcile_connector_node(session, node, utcnow(), max_attempts=3)
    assert node.status == expected
    assert "Connection needs attention" in node.error_samples[-1]["message"]
