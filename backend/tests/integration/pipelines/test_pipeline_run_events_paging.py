"""A run's event log returns its newest events and pages back to the first."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines import ManagedPipelineRunEvent
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_node_inputs
from backend.tests.support.pipeline_writebacks import (
    _persist_notification_run,
    seal_pipeline_fixture_output,
)

pytestmark = pytest.mark.integration


def _run_with_events(
    db_session, project, count: int, *, same_instant: bool = False, node_key: str | None = None
) -> tuple[str, list[str]]:
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        node = _persist_notification_run(db_session, project, config={})
        seal_node_inputs(
            db_session,
            project=project,
            definition_node=ExecutionNode(
                node_key=node.node_key,
                node_type=node.node_type,
                config={},
                dependencies=[],
                enabled=True,
            ),
            run_node=node,
            run_nodes={node.node_key: node},
        )
        node.counts = {"rows": 1}
        node.output_assets = [{"asset_kind": "primitive_asset_bundle", "rows": ["ok"]}]
        seal_pipeline_fixture_output(db_session, project, node)
        start = datetime(2026, 11, 11, 5, 0, tzinfo=timezone.utc)
        event_ids = [uuid.uuid4() for _ in range(count)]
        if same_instant:
            # Ties on emitted_at fall back to id order, so sort to match.
            event_ids.sort()
        events = [
            ManagedPipelineRunEvent(
                id=event_ids[index],
                tenant_id=project.tenant_id,
                project_id=project.id,
                run_id=node.run_id,
                node_key=node_key or node.node_key,
                kind="node.progress",
                payload={"index": index},
                emitted_at=start if same_instant else start + timedelta(seconds=index),
            )
            for index in range(count)
        ]
        db_session.add_all(events)
        db_session.commit()
        return str(node.run_id), [str(event.id) for event in events]


def test_events_page_from_the_newest_back_to_the_first(db_session, project, admin_client):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    run_id, ids = _run_with_events(db_session, project, 5)
    url = f"/api/admin/pipelines/runs/{run_id}/events"

    newest = admin_client.get(url, params={"limit": 2})
    assert newest.status_code == 200, newest.text
    assert [row["id"] for row in newest.json()] == ids[3:5]

    middle = admin_client.get(url, params={"limit": 2, "before": ids[3]})
    assert middle.status_code == 200, middle.text
    assert [row["id"] for row in middle.json()] == ids[1:3]

    first = admin_client.get(url, params={"limit": 2, "before": ids[1]})
    assert [row["id"] for row in first.json()] == ids[0:1]

    everything = admin_client.get(url, params={"limit": 2000})
    assert [row["id"] for row in everything.json()] == ids


def test_paging_from_an_event_of_another_run_is_refused(db_session, project, admin_client):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    run_id, _ids = _run_with_events(db_session, project, 2)
    _other_run, other_ids = _run_with_events(db_session, project, 2)

    response = admin_client.get(
        f"/api/admin/pipelines/runs/{run_id}/events", params={"before": other_ids[0]}
    )
    assert response.status_code == 404


def test_events_written_in_the_same_instant_page_by_id(db_session, project, admin_client):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    run_id, ids = _run_with_events(db_session, project, 4, same_instant=True)
    url = f"/api/admin/pipelines/runs/{run_id}/events"

    newest = admin_client.get(url, params={"limit": 2})
    assert [row["id"] for row in newest.json()] == ids[2:4]

    earlier = admin_client.get(url, params={"limit": 2, "before": ids[2]})
    assert [row["id"] for row in earlier.json()] == ids[0:2]


def test_events_filter_to_one_step(db_session, project, admin_client):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    run_id, ids = _run_with_events(db_session, project, 3, node_key="busy_step")
    url = f"/api/admin/pipelines/runs/{run_id}/events"

    busy = admin_client.get(url, params={"node_key": "busy_step"})
    assert busy.status_code == 200, busy.text
    assert [row["id"] for row in busy.json()] == ids

    quiet = admin_client.get(url, params={"node_key": "quiet_step"})
    assert quiet.json() == []
