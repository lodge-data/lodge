"""Viewer analytics use the real durable worker and bounded API reads."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections import viewer_requests
from backend.core.network.projections.binary import requests
from backend.models.workspaces.network_graph_artifact_requests import NetworkGraphArtifactRequest
from backend.modules.asset_graph.assets.network_graph_binary_artifact import (
    _ArtifactMonitor,
    materialize_network_graph_binary_artifact,
)
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_viewer_analysis_authority import (
    job as job,
)
from backend.tests.integration.access.test_viewer_analysis_authority import (
    member as member,
)
from backend.tests.integration.access.test_viewer_analysis_authority import (
    worker,
)
from backend.tests.support.database_roles import owner_role
from backend.tests.support.guest_access import define_dimension, restrict_operation, restrict_record
from backend.tests.support.http_fixtures import _token_for
from backend.tests.support.test_database import RUNTIME_ROLE

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _prepare(monkeypatch, db_session, project, member, job, client):
    _, projection, identifiers = job
    keys = define_dimension(db_session, project, "queued-analysis", ["staff"])
    restrict_operation(db_session, keys, "entity", identifiers[0], "export", "staff")
    restrict_record(db_session, keys, "entities", identifiers[1], "staff")
    monkeypatch.setattr(viewer_requests, "INLINE_NODES", 0)
    monkeypatch.setattr(requests, "enqueue_asset_execution", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "backend.api.network.entities._projection_status",
        lambda *args, **kwargs: (projection, "fresh", projection.graph_signature),
    )

    @contextmanager
    def worker_session():
        # Share the fixture transaction while matching production's separate
        # privileged job state and non-owner source-reader sessions.
        source = get_access_principal() is not None
        if source:
            db_session.execute(text(f'SET LOCAL ROLE "{RUNTIME_ROLE}"'))
        try:
            yield db_session
        finally:
            if source:
                db_session.execute(text("SET LOCAL ROLE NONE"))

    monkeypatch.setattr("backend.workers.runtime.get_session", worker_session)
    monkeypatch.setattr(_ArtifactMonitor, "cancel_requested", lambda self: False)
    monkeypatch.setattr(_ArtifactMonitor, "cancel_requested_fresh", lambda self: False)
    monkeypatch.setattr(_ArtifactMonitor, "_persist", lambda *args: None)
    client.headers.update(
        {"Authorization": f"Bearer {_token_for(member)}", "X-Tenant-Id": str(project.tenant_id)}
    )
    path = (
        f"/api/network/entity/{identifiers[0]}?project_id={project.id}&include_relationships=false"
    )
    response = client.get(path)
    assert response.status_code == 202, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "network_analysis_pending"
    request = db_session.get(
        NetworkGraphArtifactRequest, uuid.UUID(detail["artifact_request"]["id"])
    )
    return path, request, identifiers


def test_preparation_worker_and_bounded_delivery(
    monkeypatch,
    db_session,
    project,
    member,
    job,
    client,
    admin_user,
):
    path, request, _ = _prepare(monkeypatch, db_session, project, member, job, client)
    progress = []
    monkeypatch.setattr(
        _ArtifactMonitor, "progress", lambda self, phase, *args, **kwargs: progress.append(phase)
    )
    with tenant_scope(project.tenant_id), worker(monkeypatch), owner_role(db_session):
        materialize_network_graph_binary_artifact(
            context=SimpleNamespace(
                session=db_session, partition_key=str(request.id), deadline=None
            )
        )
    assert "graph_betweenness" in progress and "analysis_complete" in progress
    response = client.get(path)
    assert response.status_code == 200, response.text
    assert response.json()["metrics"]["status"] == "fresh"
    assert response.json()["metrics"]["degree"] == 0
    from backend.core.network.projections.viewer_analysis_authority import read_analysis

    with _as(project, member):
        assert read_analysis(db_session, request.id, [])["summary"]["entities"] == 1
    control = f"/api/network/graph/binary/artifact-requests/{request.id}"
    assert client.get(control).status_code == 200
    client.headers["Authorization"] = f"Bearer {_token_for(admin_user)}"
    assert client.get(control).status_code == 404
    assert client.post(control + "/cancel").status_code == 404


def test_cancel_during_native_analysis_never_publishes(
    monkeypatch,
    db_session,
    project,
    member,
    job,
    client,
):
    _, request, identifiers = _prepare(monkeypatch, db_session, project, member, job, client)
    cancelled = {"value": False}

    def progress(self, phase, *args, **kwargs):
        if phase == "graph_betweenness":
            cancelled["value"] = True

    monkeypatch.setattr(_ArtifactMonitor, "progress", progress)
    monkeypatch.setattr(_ArtifactMonitor, "cancel_requested_fresh", lambda self: cancelled["value"])
    with tenant_scope(project.tenant_id), worker(monkeypatch), owner_role(db_session):
        materialize_network_graph_binary_artifact(
            context=SimpleNamespace(
                session=db_session, partition_key=str(request.id), deadline=None
            )
        )
    from backend.core.network.projections.viewer_analysis_authority import read_analysis

    db_session.refresh(request)
    assert request.status == "cancelled"
    with _as(project, member):
        assert read_analysis(db_session, request.id, identifiers) is None
