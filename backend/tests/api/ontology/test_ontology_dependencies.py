"""Typed dependency reads: complete paths, bounded work and denied bridges."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.layer_scope import GraphLayer, graph_layer_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.permissions import add_member
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def graph(session: Session, project: Project):
    nodes = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="part",
            canonical_name=name,
            properties={},
        )
        for name in ["steel", "usage", "assembly", "job", "unrelated"]
    ]
    session.add_all(nodes)
    links = [
        (1, 0, "consumes"),
        (1, 2, "parent"),
        (3, 2, "makes"),
        (4, 2, "unrelated"),
        (2, 0, "cycle"),
    ]
    edges = [
        EntityRelationship(
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=nodes[a].id,
            to_entity_id=nodes[b].id,
            relationship_type=kind,
        )
        for a, b, kind in links
    ]
    session.add_all(edges)
    session.commit()
    with graph_layer_scope(GraphLayer.ALL):
        materialize_network_graph_projection(
            session, project_id=project.id, tenant_id=project.tenant_id
        )
    session.commit()
    return nodes, edges


def body(root: Entity):
    return {
        "entity_ids": [str(root.id)],
        "rules": [
            {
                "state": "root",
                "relationship_type": "consumes",
                "direction": "inbound",
                "next_state": "usage",
            },
            {
                "state": "usage",
                "relationship_type": "parent",
                "direction": "outbound",
                "next_state": "part",
            },
            {
                "state": "part",
                "relationship_type": "makes",
                "direction": "inbound",
                "next_state": "job",
            },
            {
                "state": "part",
                "relationship_type": "cycle",
                "direction": "outbound",
                "next_state": "root",
            },
        ],
    }


def test_dependency_paths_are_typed_directed_and_cycle_safe(
    admin_client: TestClient, db_session: Session, project: Project
):
    nodes, edges = graph(db_session, project)
    response = admin_client.post(
        f"/api/ontology/dependencies?project_id={project.id}", json=body(nodes[0])
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["complete"] is True
    assert {r["id"] for r in result["nodes"]} == {str(n.id) for n in nodes[:4]}
    assert result["states"]["job"] == [str(nodes[3].id)]
    assert len(result["edges"]) == 4
    assert all("x" not in n and "properties" not in n for n in result["nodes"])


@pytest.mark.parametrize("limit", ["max_nodes", "max_edges", "max_hops"])
def test_dependency_limits_refuse_incomplete_answers(
    admin_client: TestClient, db_session: Session, project: Project, limit: str
):
    nodes, _ = graph(db_session, project)
    request = body(nodes[0])
    request[limit] = 1
    response = admin_client.post(
        f"/api/ontology/dependencies?project_id={project.id}", json=request
    )
    assert response.status_code == 413, response.text
    assert "complete" not in response.json()


def test_dependency_unknown_roots_do_not_leak(
    admin_client: TestClient, db_session: Session, project: Project
):
    nodes, _ = graph(db_session, project)
    request = body(nodes[0])
    request["entity_ids"] = [str(uuid.uuid4())]
    response = admin_client.post(
        f"/api/ontology/dependencies?project_id={project.id}", json=request
    )
    assert response.status_code == 404


def _viewer(db_session: Session, project: Project, normal_user: User) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()


def test_a_restricted_entity_blocks_transit_until_the_reader_is_cleared(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
):
    nodes, _ = graph(db_session, project)
    _viewer(db_session, project, normal_user)
    node_ids = [str(node.id) for node in nodes]
    request = body(nodes[0])
    defined = define_dimension(db_session, project, "parts", ["staff"])
    restrict_entity(db_session, defined, nodes[2].id, "staff")
    db_session.commit()

    response = user_client.post(f"/api/ontology/dependencies?project_id={project.id}", json=request)
    assert response.status_code == 200, response.text
    assert {r["id"] for r in response.json()["nodes"]} == set(node_ids[:2])
    assert "job" not in response.json()["states"]
    assert node_ids[2] not in response.text

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    cleared = user_client.post(f"/api/ontology/dependencies?project_id={project.id}", json=request)
    assert cleared.status_code == 200, cleared.text
    assert {r["id"] for r in cleared.json()["nodes"]} == set(node_ids[:4])


def test_a_restricted_relationship_is_never_followed(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
):
    nodes, edges = graph(db_session, project)
    _viewer(db_session, project, normal_user)
    edge_id = edges[1].id
    defined = define_dimension(db_session, project, "links", ["staff"])
    # usage -parent-> assembly is the only bridge to the assembly and its job.
    restrict_record(db_session, defined, "entity_relationships", edge_id, "staff")
    db_session.commit()

    response = user_client.post(
        f"/api/ontology/dependencies?project_id={project.id}", json=body(nodes[0])
    )
    assert response.status_code == 200, response.text
    assert {r["id"] for r in response.json()["nodes"]} == {str(n.id) for n in nodes[:2]}
    assert str(edge_id) not in response.text


def test_dependency_rejects_invalid_rules_and_excess_scope(
    admin_client: TestClient, db_session: Session, project: Project
):
    nodes, _ = graph(db_session, project)
    request = body(nodes[0])
    request["rules"][0]["direction"] = "both"
    assert (
        admin_client.post(
            f"/api/ontology/dependencies?project_id={project.id}", json=request
        ).status_code
        == 422
    )
    request = body(nodes[0])
    request["max_nodes"] = 10001
    assert (
        admin_client.post(
            f"/api/ontology/dependencies?project_id={project.id}", json=request
        ).status_code
        == 422
    )


def test_dependency_missing_projection_is_409(
    admin_client: TestClient, db_session: Session, project: Project
):
    root = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="part",
        canonical_name="steel",
    )
    db_session.add(root)
    db_session.commit()
    response = admin_client.post(
        f"/api/ontology/dependencies?project_id={project.id}", json=body(root)
    )
    assert response.status_code == 409, response.text
    assert "complete" not in response.json()


def test_dependency_answers_from_built_projection_after_property_writes(
    admin_client: TestClient, db_session: Session, project: Project
):
    nodes, _ = graph(db_session, project)
    fresh = admin_client.post(
        f"/api/ontology/dependencies?project_id={project.id}", json=body(nodes[0])
    )
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["projection_fresh"] is True
    # An operation updating a traversed record's properties, and a new unrelated
    # record, change no projected structure: the walk still answers, and says so.
    nodes[1].properties = {**(nodes[1].properties or {}), "phase": "expedite_approved"}
    db_session.add(nodes[1])
    db_session.add(
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="part",
            canonical_name="added after projection",
        )
    )
    db_session.commit()
    response = admin_client.post(
        f"/api/ontology/dependencies?project_id={project.id}", json=body(nodes[0])
    )
    assert response.status_code == 200, response.text
    assert response.json()["projection_fresh"] is False
    assert {n["id"] for n in response.json()["nodes"]} == {n["id"] for n in fresh.json()["nodes"]}


def test_dependency_projection_for_another_revision_is_409(
    admin_client: TestClient, db_session: Session, project: Project
):
    nodes, _ = graph(db_session, project)
    projection = db_session.exec(
        select(NetworkGraphProjection).where(NetworkGraphProjection.project_id == project.id)
    ).all()
    assert projection
    for p in projection:
        p.metadata_json = {
            **(p.metadata_json or {}),
            "active_entity_graph_revision_id": str(uuid.uuid4()),
        }
        db_session.add(p)
    db_session.commit()
    response = admin_client.post(
        f"/api/ontology/dependencies?project_id={project.id}", json=body(nodes[0])
    )
    assert response.status_code == 409, response.text
    assert "nodes" not in response.json()


def test_dependency_non_member_is_refused(
    user_client: TestClient, db_session: Session, project: Project
):
    nodes, _ = graph(db_session, project)
    response = user_client.post(
        f"/api/ontology/dependencies?project_id={project.id}", json=body(nodes[0])
    )
    assert response.status_code in (403, 404), response.text
    assert "nodes" not in response.json()


def test_dependency_direction_is_enforced_and_siblings_are_not_reached(
    admin_client: TestClient, db_session: Session, project: Project
):
    nodes, _ = graph(db_session, project)
    request = body(nodes[0])
    # "makes" runs job -> assembly; walking it outbound from assembly finds
    # nothing, so the job and the unrelated entity must stay out of the result.
    request["rules"][2]["direction"] = "outbound"
    response = admin_client.post(
        f"/api/ontology/dependencies?project_id={project.id}", json=request
    )
    assert response.status_code == 200, response.text
    ids = {r["id"] for r in response.json()["nodes"]}
    assert str(nodes[3].id) not in ids
    assert str(nodes[4].id) not in ids
