"""Recent whole-world demand survives projection refresh with its exact filters."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from backend.core.network.projections import geo_prewarm as prewarm
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.models.workspaces.network_graph_artifact_requests import NetworkGraphArtifactRequest
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.runtime.deadline import GraphExecutionCancelled

pytestmark = pytest.mark.integration


def _projection(session, project):
    projection = NetworkGraphProjection(
        project_id=project.id,
        tenant_id=project.tenant_id,
        graph_signature="current",
        layout_algorithm="test",
        geo_node_count=5,
        node_count=5,
        edge_count=4,
    )
    session.add(projection)
    session.flush()
    return projection


def _request(session, projection, **changes):
    values = dict(
        project_id=projection.project_id,
        projection_id=projection.id,
        tenant_id=projection.tenant_id,
        project_branch_id=projection.project_branch_id,
        projection_signature="older",
        dedupe_key=str(uuid.uuid4()),
        scope_key="__default__",
        variant="window",
        space=prewarm.SPACE_LNGLAT,
        include_labels=True,
        max_nodes=prewarm.GEO_WORLD_WINDOW_MAX_NODES,
        max_edges=1,
        bbox_json=list(prewarm.GEO_WORLD_BBOX),
        filters_json={"entity_types": ["person"], "center_entity_ids": []},
    )
    values.update(changes)
    row = NetworkGraphArtifactRequest(**values)
    session.add(row)
    session.flush()
    return row


def test_filtered_world_is_ready_with_current_budget_and_committed_between_builds(
    db_session: Session,
    project,
    monkeypatch,
):
    projection = _projection(db_session, project)
    _request(
        db_session,
        projection,
        include_labels=False,
        color_property="score",
        filters_json={
            "entity_types": ["person"],
            "relationship_types": ["works_at"],
            "prop": ["score:gte:5"],
            "hops": 1,
        },
    )
    events = []
    calls = []

    def build(session, **kwargs):
        calls.append(kwargs)
        events.append("build")

    monkeypatch.setattr(prewarm, "ensure_network_graph_binary_window_artifact", build)
    prewarm.prewarm_network_graph_geo_world_artifact(
        db_session, projection=projection, commit=lambda: events.append("commit")
    )
    assert events == ["build", "commit", "build", "commit"]
    assert calls[0]["filters"] is None
    assert calls[1]["filters"] == GeoWindowFilters(
        entity_types=("person",), relationship_types=("works_at",), prop=("score:gte:5",)
    )
    assert calls[1]["color_property"] == "score"
    assert calls[1]["include_labels"] is False
    assert calls[1]["max_edges"] == 4  # Do not replay the older revision's cap of 1.
    assert all(call["refresh_placement"] is False for call in calls)


@pytest.mark.parametrize(
    "changes",
    [
        {"tenant_id": None},
        {"request_kind": "public"},
        {"space": "projection"},
        {"max_nodes": 1},
        {"bbox_json": [0, 0, 1, 1]},
        {"variant": "full"},
        {"created_at": datetime.now(timezone.utc) - timedelta(days=8)},
        {"filters_json": {"center_entity_ids": [str(uuid.uuid4())]}},
    ],
)
def test_ineligible_requests_cannot_crowd_out_world_demand(db_session, project, changes):
    projection = _projection(db_session, project)
    eligible = _request(db_session, projection)
    for _ in range(20):
        _request(db_session, projection, **changes)
    assert prewarm._recently_requested_views(db_session, projection=projection) == [
        prewarm.WorldView(filters=GeoWindowFilters(entity_types=("person",)))
    ]
    assert eligible.projection_signature != projection.graph_signature


def test_other_projection_is_not_reused(db_session, project):
    projection = _projection(db_session, project)
    other = _projection(db_session, project)
    _request(db_session, other)
    assert prewarm._recently_requested_views(db_session, projection=projection) == []


def test_other_project_demand_is_not_reused(db_session, project):
    from backend.models.projects.projects import Project

    projection = _projection(db_session, project)
    other = Project(name="Other map", owner_id=project.owner_id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.flush()
    _request(db_session, projection, project_id=other.id)
    assert prewarm._recently_requested_views(db_session, projection=projection) == []


def test_other_branch_demand_is_not_reused(db_session, project):
    from backend.tests.support.main_membership import create_branch

    projection = _projection(db_session, project)
    branch = create_branch(db_session, project, "Draft map")
    from backend.core.ontology.branch_scope import selected_branch_scope

    with selected_branch_scope(branch.id):
        _request(db_session, projection, project_branch_id=branch.id)
    assert prewarm._recently_requested_views(db_session, projection=projection) == []


def test_refreshed_filtered_world_serves_first_request_without_a_build(
    admin_client,
    db_session,
    project,
    monkeypatch,
):
    from backend.core.network.projections.materialization import (
        materialize_committed_network_graph_projection,
        materialize_network_graph_projection,
    )
    from backend.tests.api.network.test_geo_window_artifact_build import WORLD_QUERY, _seed_placed_graph
    from backend.tests.support.geo_seed_helpers import force_worker_window_builds

    _seed_placed_graph(db_session, project)
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    _request(db_session, projection, filters_json={"entity_types": ["facility"]})
    _request(db_session, projection, filters_json={"entity_types": ["facility", "person"]})
    _request(
        db_session,
        projection,
        filters_json={"entity_types": ["facility", "person"]},
        color_property="latitude",
    )
    db_session.commit()
    materialize_committed_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    force_worker_window_builds(monkeypatch)

    def refuse_build(*args, **kwargs):
        raise AssertionError("the filtered world must already be prepared")

    monkeypatch.setattr(
        "backend.core.network.projections.binary.cache.build_network_graph_binary_window",
        refuse_build,
    )
    before = db_session.exec(select(NetworkGraphArtifactRequest)).all()
    for suffix in (
        "",
        "&entity_types=facility",
        "&entity_types=facility&entity_types=person",
        "&entity_types=facility&entity_types=person&color_property=latitude",
    ):
        response = admin_client.get(
            f"/api/network/graph/binary?project_id={project.id}{WORLD_QUERY}{suffix}"
        )
        assert response.status_code == 200, response.text
        assert int(response.headers["x-lodge-network-graph-nodes"]) == 2
    after = db_session.exec(select(NetworkGraphArtifactRequest)).all()
    assert [r.id for r in before] == [r.id for r in after]


def test_default_and_equivalent_filters_do_not_spend_variant_budget(db_session, project):
    projection = _projection(db_session, project)
    _request(db_session, projection, filters_json={"entity_types": ["outside_budget"]})
    _request(db_session, projection, filters_json={"entity_types": ["old"]})
    _request(db_session, projection, color_property="score")
    _request(db_session, projection, filters_json={"entity_types": ["a", "b"]})
    _request(db_session, projection, filters_json={"entity_types": ["b", "a"]})
    _request(db_session, projection, filters_json={})
    views = prewarm._recently_requested_views(db_session, projection=projection)
    assert len(views) == 3
    assert views[0].filters.cache_token() == GeoWindowFilters(entity_types=("a", "b")).cache_token()
    assert views[1].color_property == "score"
    assert views[2].filters == GeoWindowFilters(entity_types=("old",))


def test_cancellation_between_artifacts_stops_next_build(monkeypatch):
    monkeypatch.setattr(
        prewarm, "_recently_requested_views", lambda *a, **k: [prewarm.WorldView(False)]
    )
    monkeypatch.setattr(prewarm, "window_budget_for_projection", lambda *a, **k: (5, 4))
    built = []
    monkeypatch.setattr(
        prewarm, "ensure_network_graph_binary_window_artifact", lambda *a, **k: built.append(k)
    )

    def progress(stage, **kwargs):
        if kwargs["items"] == 1:
            raise GraphExecutionCancelled("cancelled")

    with pytest.raises(GraphExecutionCancelled):
        prewarm.prewarm_network_graph_geo_world_artifact(
            object(), projection=SimpleNamespace(geo_node_count=5), progress_callback=progress
        )
    assert len(built) == 1


@pytest.mark.parametrize("count", [0, prewarm.GEO_WORLD_WINDOW_MAX_NODES + 1])
def test_worlds_outside_the_budget_do_not_read_demand_or_build(count, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("an empty or oversized world must not prewarm")

    monkeypatch.setattr(prewarm, "_recently_requested_views", forbidden)
    monkeypatch.setattr(prewarm, "ensure_network_graph_binary_window_artifact", forbidden)
    prewarm.prewarm_network_graph_geo_world_artifact(
        object(), projection=SimpleNamespace(geo_node_count=count)
    )


def test_malformed_historical_filters_are_reported_and_skipped(db_session, project, caplog):
    projection = _projection(db_session, project)
    row = _request(db_session, projection, filters_json={"hops": "invalid"})
    assert prewarm._recently_requested_views(db_session, projection=projection) == []
    assert str(row.id) in caplog.text
    assert "Skipping malformed world map request" in caplog.text
