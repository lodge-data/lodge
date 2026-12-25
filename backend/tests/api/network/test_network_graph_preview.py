"""Bounded profile windows omit expensive totals without bypassing record access."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.network import graph_build
from backend.core.network.projections import materialize_network_graph_projection
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.guest_access import define_dimension, restrict_entity, restrict_record

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]
_TOTAL_KEYS = {"total_entities", "total_relationships", "communities_detected"}


def _no_totals(*args, **kwargs):
    raise AssertionError("Preview must not enumerate the whole projection to count it")


@pytest.fixture
def preview_graph(db_session: Session, project: Project):
    a, b, secret = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=name,
            mention_count=2,
            properties={},
        )
        for name in ("Visible A", "Visible B", "Secret")
    ]
    db_session.add_all([a, b, secret])
    db_session.flush()
    edges = [
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=a.id,
            to_entity_id=target.id,
            relationship_type=kind,
            properties={},
        )
        for target, kind in ((b, "knows"), (b, "secret_link"), (secret, "knows"))
    ]
    db_session.add_all(edges)
    db_session.commit()
    projection = materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    defined = define_dimension(db_session, project, "clearance", ["secret"])
    restrict_entity(db_session, defined, secret.id, "secret")
    restrict_record(db_session, defined, "entity_relationships", edges[1].id, "secret")
    db_session.commit()
    return a, b, secret, edges, projection


def test_preview_omits_totals_but_keeps_restricted_records_out(
    user_client,
    db_session: Session,
    project: Project,
    normal_user: User,
    preview_graph,
    monkeypatch: pytest.MonkeyPatch,
):
    a, b, secret, edges, _ = preview_graph
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    db_session.commit()
    monkeypatch.setattr("backend.api.network.graph_build.gated_projection_counts", _no_totals)
    response = user_client.get(
        "/api/network/graph",
        params={
            "project_id": str(project.id),
            "center_entity_id": str(a.id),
            "hops": 2,
            "max_nodes": 10,
            "max_edges": 10,
            "include_totals": False,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert {node["id"] for node in body["nodes"]} == {str(a.id), str(b.id)}
    assert [edge["id"] for edge in body["edges"]] == [str(edges[0].id)]
    assert not _TOTAL_KEYS.intersection(body["meta"])
    assert body["meta"]["returned_nodes"] == 2
    assert body["meta"]["returned_edges"] == 1
    assert body["meta"]["graph_window"]["has_more_nodes"] is False
    assert "Secret" not in response.text
    assert "secret_link" not in response.text


@pytest.mark.parametrize("stale", [False, True])
def test_blocked_preview_does_not_count_missing_or_stale_graph(
    admin_client,
    db_session: Session,
    project: Project,
    preview_graph,
    monkeypatch,
    stale,
):
    _, _, _, _, projection = preview_graph
    if stale:
        projection.layout_algorithm = "obsolete"
        db_session.add(projection)
    else:
        db_session.delete(projection)
    db_session.commit()
    monkeypatch.setattr("backend.api.network.projection_state.gated_projection_counts", _no_totals)
    response = admin_client.get(
        "/api/network/graph",
        params={
            "project_id": str(project.id),
            "include_totals": False,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["nodes"] == body["edges"] == []
    assert body["meta"]["graph_projection"]["status"] == ("stale" if stale else "missing")
    assert not _TOTAL_KEYS.intersection(body["meta"])


def test_default_request_counts_only_the_callers_records(admin_client, project, preview_graph):
    response = admin_client.get("/api/network/graph", params={"project_id": str(project.id)})
    assert response.status_code == 200, response.text
    assert response.json()["meta"]["total_entities"] == 2
    assert response.json()["meta"]["total_relationships"] == 1


def test_viewport_tile_sets_a_hard_database_statement_timeout(
    admin_client, project, preview_graph, monkeypatch
):
    observed: dict[str, str] = {}
    load_tile = graph_build.load_projected_graph_tile

    def record_timeout(session, **kwargs):
        observed["statement_timeout"] = session.execute(text("SHOW statement_timeout")).scalar_one()
        return load_tile(session, **kwargs)

    monkeypatch.setattr(graph_build, "load_projected_graph_tile", record_timeout)
    response = admin_client.get(
        "/api/network/graph",
        params={
            "project_id": str(project.id),
            "min_x": -10,
            "min_y": -10,
            "max_x": 10,
            "max_y": 10,
            "tile": True,
        },
    )

    assert response.status_code == 200, response.text
    assert observed == {"statement_timeout": "15s"}


def test_preview_still_requires_project_access(user_client, project, preview_graph):
    response = user_client.get(
        "/api/network/graph",
        params={
            "project_id": str(project.id),
            "include_totals": False,
        },
    )
    assert response.status_code == 404, response.text


def test_omitted_totals_reject_geographic_requests(admin_client, project):
    response = admin_client.get(
        "/api/network/graph",
        params={
            "project_id": str(project.id),
            "space": "lnglat",
            "include_totals": False,
        },
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "include_totals=false requires projection space"
