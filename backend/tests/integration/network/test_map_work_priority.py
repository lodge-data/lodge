"""A requested map build precedes queued background card preparation."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.projects.projects import Project
from backend.modules.asset_graph.dispatch.status import next_retry_rows

pytestmark = pytest.mark.integration


def test_requested_map_precedes_older_card_preparation(db_session: Session, project: Project):
    now = datetime.now(timezone.utc)
    background = AssetGraphExecution(
        asset_key="entity_brief_refresh",
        tenant_id=project.tenant_id,
        partition_key=str(project.id),
        dedupe_key=f"background-{uuid.uuid4()}",
        next_attempt_at=now - timedelta(minutes=10),
    )
    requested = AssetGraphExecution(
        asset_key="network_graph_binary_artifact",
        tenant_id=project.tenant_id,
        partition_key=str(uuid.uuid4()),
        dedupe_key=f"map-{uuid.uuid4()}",
        next_attempt_at=now,
    )
    db_session.add_all([background, requested])
    db_session.flush()

    assert [row.id for row in next_retry_rows(db_session, now=now, limit=1)] == [requested.id]
