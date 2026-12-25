"""The queued geographic window build completes end to end."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.auth.tokens import issue_token_pair
from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary import cache as binary_cache
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.access.users import User
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.models.workspaces.network_graph_artifact_requests import (
    NetworkGraphArtifactRequest,
    NetworkGraphArtifactRequestStatus,
)
from backend.modules.asset_graph.dispatch.retry import drain_retry_queue
from backend.tests.support.geo_seed_helpers import (
    bind_facility_type,
    force_worker_window_builds,
    place_facility,
)
from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph

# The pane's first geographic request, byte for byte. Its twin is pinned in
# frontend/src/modules/network-analysis/networkGraphParams.world.test.ts; the
# prewarmed artifact key is only useful while the two agree.
WORLD_QUERY = (
    "&space=lnglat&max_nodes=100000&max_edges=200000&include_labels=true"
    "&min_x=-180&min_y=-90&max_x=180&max_y=90"
)


def _seed_placed_graph(db_session: Session, project: Project) -> None:
    bind_facility_type(db_session, project)
    place_facility(db_session, project, "Huntsville Plant", lon=-86.58, lat=34.73)
    place_facility(db_session, project, "Dallas Plant", lon=-96.80, lat=32.78)
    db_session.commit()


def _request_rows(db_session: Session) -> list[NetworkGraphArtifactRequest]:
    db_session.expire_all()
    return list(db_session.exec(select(NetworkGraphArtifactRequest)).all())


pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_geo_window_request_builds_after_drain(
    admin_client: TestClient,
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A geographic viewport miss queues a build that the drain completes.

    The build ran for the first time in production only once its request row
    survived the response; it failed immediately because the deadline scope's
    SQL hook needs ``record_sql`` on the monitor. This drives the whole path.
    """
    import backend.workers.runtime as worker_runtime

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda **kwargs: None,
    )
    force_worker_window_builds(monkeypatch)
    _seed_graph(db_session, project)
    materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()

    response = admin_client.get(
        f"/api/network/graph/binary?project_id={project.id}"
        "&space=lnglat&max_nodes=10&min_x=-10&min_y=-10&max_x=10&max_y=10"
    )
    assert response.status_code == 202, response.text
    request_id = response.json()["graph_projection"]["artifact_request"]["id"]

    # The shared test database also contains retry work from other fixtures.
    # This worker's session factory belongs only to the project under test.
    from backend.models.assets.graph_executions import AssetGraphExecution

    queued = db_session.exec(
        select(AssetGraphExecution).where(
            AssetGraphExecution.asset_key == "network_graph_binary_artifact",
            AssetGraphExecution.partition_key == request_id,
        )
    ).one()
    assert queued.status == "queued"
    monkeypatch.setattr(
        "backend.modules.asset_graph.dispatch.retry.next_retry_rows",
        lambda session, **kwargs: [queued],
    )
    runs = drain_retry_queue(db_session, now=datetime.now(timezone.utc), limit=10)
    assert runs, "the queued build was not picked up"
    for run in runs:
        for item in run.per_asset:
            assert item.error is None, item.error

    db_session.expire_all()
    request = db_session.exec(
        select(NetworkGraphArtifactRequest).where(NetworkGraphArtifactRequest.id == request_id)
    ).one()
    assert request.status == "succeeded", request.last_error


def test_fresh_projection_serves_the_world_artifact_it_prewarmed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The pane's first request is answered from the projection's own output.

    No build runs in the request and no request row is written: the world
    artifact is part of the projection revision, built once with it.
    """
    _seed_placed_graph(db_session, project)
    materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()

    def refuse_to_build(*_args, **_kwargs):
        raise AssertionError("the world artifact should already exist")

    monkeypatch.setattr(binary_cache, "build_network_graph_binary_window", refuse_to_build)

    response = admin_client.get(f"/api/network/graph/binary?project_id={project.id}{WORLD_QUERY}")
    assert response.status_code == 200, response.text
    assert response.headers["X-Lodge-Network-Graph-Nodes"] == "2"
    assert _request_rows(db_session) == []


def test_small_projection_packs_a_viewport_miss_inside_the_request(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """A cache miss on a small projection is an answer, not a job."""
    _seed_placed_graph(db_session, project)
    materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()

    response = admin_client.get(
        f"/api/network/graph/binary?project_id={project.id}"
        "&space=lnglat&max_nodes=10&min_x=-100&min_y=30&max_x=-80&max_y=40"
    )
    assert response.status_code == 200, response.text
    assert response.headers["X-Lodge-Network-Graph-Nodes"] == "2"
    assert _request_rows(db_session) == []


def test_retry_requeues_a_failed_build_under_the_selected_branch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The retry route must find the row the 202 named, on a branch."""
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda **kwargs: None,
    )
    force_worker_window_builds(monkeypatch)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Retry branch",
    )
    db_session.add(branch)
    db_session.commit()
    headers = {"X-Lodge-Branch-Id": str(branch.id)}
    with project_branch_scope(branch.id):
        _seed_graph(db_session, project)
        materialize_network_graph_projection(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        db_session.commit()

    response = admin_client.get(
        f"/api/network/graph/binary?project_id={project.id}"
        "&space=lnglat&max_nodes=10&min_x=-10&min_y=-10&max_x=10&max_y=10",
        headers=headers,
    )
    assert response.status_code == 202, response.text
    request_id = response.json()["graph_projection"]["artifact_request"]["id"]

    with project_branch_scope(branch.id):
        request = db_session.exec(
            select(NetworkGraphArtifactRequest).where(NetworkGraphArtifactRequest.id == request_id)
        ).one()
        request.status = NetworkGraphArtifactRequestStatus.FAILED
        request.last_error = "AttributeError: artifact build failed"
        request.finished_at = datetime.now(timezone.utc)
        db_session.add(request)
        db_session.commit()

    retried = admin_client.post(
        f"/api/network/graph/binary/artifact-requests/{request_id}/retry",
        headers=headers,
    )
    assert retried.status_code == 202, retried.text
    assert retried.json()["artifact_request"]["status"] == "queued"


def test_a_project_past_its_inline_budget_queues_the_build(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Minting misses is bounded: past the minute budget a miss is worker work."""
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "backend.api.network.graph_binary_helpers._consume_inline_build_token",
        lambda _project_id: False,
    )
    _seed_placed_graph(db_session, project)
    materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()

    # The prewarmed world artifact is a hit and needs no budget.
    hit = admin_client.get(f"/api/network/graph/binary?project_id={project.id}{WORLD_QUERY}")
    assert hit.status_code == 200, hit.text
    # A viewport the pane has not asked for before is a miss, and is queued.
    miss = admin_client.get(
        f"/api/network/graph/binary?project_id={project.id}"
        "&space=lnglat&max_nodes=10&min_x=-100&min_y=30&max_x=-80&max_y=40"
    )
    assert miss.status_code == 202, miss.text
    assert len(_request_rows(db_session)) == 1


def test_a_tenant_scoped_caller_cannot_see_another_tenants_request(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    provisioned_tenant: Tenant,
) -> None:
    """A system admin (no ambient tenant) sees the row; a caller from another
    tenant gets the same 404 as for a request that does not exist."""
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda **kwargs: None,
    )
    force_worker_window_builds(monkeypatch)
    _seed_graph(db_session, project)
    materialize_network_graph_projection(
        db_session, project_id=project.id, tenant_id=project.tenant_id
    )
    db_session.commit()
    response = admin_client.get(
        f"/api/network/graph/binary?project_id={project.id}"
        "&space=lnglat&max_nodes=10&min_x=-10&min_y=-10&max_x=10&max_y=10"
    )
    assert response.status_code == 202, response.text
    request_id = response.json()["graph_projection"]["artifact_request"]["id"]

    as_admin = admin_client.get(f"/api/network/graph/binary/artifact-requests/{request_id}")
    assert as_admin.status_code == 200, as_admin.text

    outsider = User(
        email="outsider@other-tenant.test",
        display_name="outsider",
        is_admin=True,
        is_active=True,
        tenant_id=provisioned_tenant.id,
    )
    db_session.add(outsider)
    db_session.commit()
    token = issue_token_pair(outsider).access_token
    as_outsider = admin_client.get(
        f"/api/network/graph/binary/artifact-requests/{request_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert as_outsider.status_code == 404, as_outsider.text
    assert as_outsider.json()["detail"] == "Artifact request not found"
