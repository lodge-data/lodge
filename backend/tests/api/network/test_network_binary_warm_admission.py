"""Large packed cache reads validate authority without rescanning graph inputs."""

from contextlib import contextmanager
from time import perf_counter

import pytest
from sqlalchemy import event, text
from sqlmodel import select

from backend.core.middleware.principal_context import principal_scope
from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary.build_control import inline_binary_work_fits
from backend.core.network.projections.binary.cache import (
    ensure_network_graph_binary_window_artifact,
)
from backend.core.network.projections.binary.constants import (
    NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY,
)
from backend.core.network.projections.binary.request_access import request_exclusion
from backend.models.knowledge.entities import Entity
from backend.models.workspaces.network_graph_artifact_requests import NetworkGraphArtifactRequest
from backend.tests.api.network.test_network_geo_placement_totals import storage as storage
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, owner_role, restrict_entity
from backend.tests.support.http_fixtures import _token_for
from backend.tests.unit.network.test_network_graph_binary_space_builders import _header
from backend.tests.unit.network.test_network_graph_geo_projection import geo_project as geo_project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@contextmanager
def _statements(engine):
    statements = []

    def record(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement.lower())

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _assert_no_graph_scan(statements):
    assert statements
    assert not any(
        name in statement
        for statement in statements
        for name in (
            "network_graph_projection_nodes",
            "network_graph_projection_edges",
            "lodge_network_binary_open_members",
        )
    ), "\n".join(statements)


def test_large_warm_http_uses_worker_counts_and_cold_http_queues_without_graph_scan(
    db_session, project, member, geo_project, client, monkeypatch, storage
):
    # 257 nodes is the first non-inline population; this exercises the actual
    # boundary rather than forcing the branch with a mocked size predicate.
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="organization",
                canonical_name=f"Extra organization {index}",
            )
            for index in range(253)
        ]
    )
    db_session.flush()
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    assert projection.node_count == 257
    assert not inline_binary_work_fits(projection)
    keys = define_dimension(db_session, project, "warm-packed", ["staff"])
    restrict_entity(db_session, keys, geo_project["dallas"].id, "staff")
    with _as(project, member), owner_role(db_session):
        _, artifact = ensure_network_graph_binary_window_artifact(
            db_session,
            projection=projection,
            max_nodes=64,
            max_edges=256,
            include_labels=False,
        )
    assert artifact["excluded_node_count"] == 1
    assert artifact["excluded_edge_count"] == 2
    db_session.commit()
    monkeypatch.setattr(
        "backend.api.network.graph_binary_service._projection_status",
        lambda *a, **k: (projection, "fresh", projection.graph_signature),
    )
    monkeypatch.setattr(
        "backend.core.network.projections.binary.requests.enqueue_asset_execution",
        lambda *a, **k: None,
    )
    client.headers.update(
        {
            "Authorization": f"Bearer {_token_for(member)}",
            "X-Tenant-Id": str(project.tenant_id),
        }
    )
    parameters = {"project_id": str(project.id), "max_nodes": 64, "max_edges": 256}
    samples = []
    with _statements(db_session.get_bind().engine) as statements:
        for _ in range(5):
            started = perf_counter()
            response = client.get("/api/network/graph/binary", params=parameters)
            samples.append((perf_counter() - started) * 1000)
            assert response.status_code == 200, response.text
            header = _header(response.content)
            assert header["total_node_count"] == 256
            assert header["total_edge_count"] == 0
    _assert_no_graph_scan(statements)
    print(f"warm_binary_257_nodes_ms={samples}")

    # Lose only the artifact metadata. Exact counts become unknown in HTTP;
    # no zero/approximate total is emitted while the persisted worker runs.
    metadata = dict(projection.metadata_json)
    metadata.pop(NETWORK_GRAPH_BINARY_WINDOW_METADATA_KEY)
    projection.metadata_json = metadata
    db_session.add(projection)
    db_session.commit()
    db_session.info.pop("_network_binary_population_counts", None)
    with _statements(db_session.get_bind().engine) as statements:
        response = client.get("/api/network/graph/binary", params=parameters)
    assert response.status_code == 202, response.text
    _assert_no_graph_scan(statements)
    pending = response.json()["graph_projection"]["artifact_request"]
    assert pending["status"] == "queued"
    assert pending["node_count"] is None
    request = db_session.exec(select(NetworkGraphArtifactRequest)).one()
    assert request.filters_json["_access_identity"].keys() == {"token"}
    with owner_role(db_session), principal_scope(None):
        exclusion = request_exclusion(db_session, request, projection)
        assert exclusion.counts_known and exclusion.count == 1 and exclusion.edge_count == 2
        _, rebuilt = ensure_network_graph_binary_window_artifact(
            db_session,
            projection=projection,
            exclusion=exclusion,
            max_nodes=64,
            max_edges=256,
            include_labels=False,
        )
        assert rebuilt["excluded_node_count"] == 1
    db_session.commit()
    with _statements(db_session.get_bind().engine) as statements:
        response = client.get("/api/network/graph/binary", params=parameters)
    assert response.status_code == 200, response.text
    _assert_no_graph_scan(statements)
    assert _header(response.content)["total_node_count"] == 256


def test_private_admission_clock_compacts_its_existing_journal(
    db_session, project, member, geo_project
):
    from backend.core.network.projections.binary.read_authority import prepare_binary_read

    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    keys = define_dimension(db_session, project, "compact-packed", ["staff"])
    restrict_entity(db_session, keys, geo_project["dallas"].id, "staff")
    with owner_role(db_session):
        db_session.execute(
            text(
                "INSERT INTO lodge_private.network_analysis_changes(project_id,xact_id) "
                "SELECT :id,-entry FROM generate_series(1,1025) entry"
            ),
            {"id": project.id},
        )
    with _as(project, member):
        prepare_binary_read(db_session, projection)
        identity = db_session.scalar(
            text("SELECT lodge_network_binary_admission_identity(:id)"), {"id": projection.id}
        )
        assert identity
        assert (
            db_session.scalar(
                text("SELECT lodge_network_binary_admission_identity(:id)"), {"id": projection.id}
            )
            == identity
        )
    with owner_role(db_session):
        assert (
            db_session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.network_analysis_changes "
                    "WHERE project_id=:id"
                ),
                {"id": project.id},
            )
            == 1
        )
