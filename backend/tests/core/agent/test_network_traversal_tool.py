"""Correctness and policy coverage for the bounded ontology traversal tool."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from sqlmodel import Session

from backend.core.agent.network_traversal import TraverseOntologyTool
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.network.projections import network_graph_signature
from backend.core.network.projections.contracts import NETWORK_GRAPH_LAYOUT_ALGORITHM
from backend.core.network.projections.inputs_watermark import (
    INPUTS_AS_OF_KEY,
    read_inputs_watermark,
)
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.permissions import add_member
from backend.tests.support.acting_person import acting_as
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_record,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_member")]


@dataclass(frozen=True)
class GraphFixture:
    projection: NetworkGraphProjection
    entities: tuple[Entity, ...]
    relationships: tuple[EntityRelationship, ...]


def _entity(project: Project, name: str, entity_type: str, **kwargs) -> Entity:
    return Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        canonical_name=name,
        mention_count=1,
        **kwargs,
    )


def _seed_graph(
    session: Session,
    project: Project,
    *,
    entities: tuple[Entity, ...],
    edges: tuple[tuple[int, int, str], ...],
    relationship_kwargs: dict | None = None,
) -> GraphFixture:
    for entity in entities:
        session.add(entity)
    session.flush()
    relationships = tuple(
        EntityRelationship(
            id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            from_entity_id=entities[source_index].id,
            to_entity_id=entities[target_index].id,
            relationship_type=relationship_type,
            confidence=0.9,
            review_status="accepted",
            **(relationship_kwargs or {}),
        )
        for source_index, target_index, relationship_type in edges
    )
    for relationship in relationships:
        session.add(relationship)
    session.commit()

    projection = NetworkGraphProjection(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        graph_signature=network_graph_signature(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        ),
        layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        metadata_json={INPUTS_AS_OF_KEY: read_inputs_watermark().isoformat()},
        node_count=len(entities),
        edge_count=len(relationships),
        community_count=1,
    )
    session.add(projection)
    session.flush()
    degrees = {entity.id: 0 for entity in entities}
    for relationship in relationships:
        degrees[relationship.from_entity_id] += 1
        degrees[relationship.to_entity_id] += 1
    for rank, entity in enumerate(entities, start=1):
        session.add(
            NetworkGraphProjectionNode(
                id=uuid.uuid4(),
                projection_id=projection.id,
                tenant_id=project.tenant_id,
                entity_id=entity.id,
                x=float(rank),
                y=0,
                degree=degrees[entity.id],
                pagerank=1 / len(entities),
                betweenness=0,
                community=1,
                lod_rank=rank,
            )
        )
    for rank, relationship in enumerate(relationships, start=1):
        session.add(
            NetworkGraphProjectionEdge(
                id=uuid.uuid4(),
                projection_id=projection.id,
                tenant_id=project.tenant_id,
                relationship_id=relationship.id,
                from_entity_id=relationship.from_entity_id,
                to_entity_id=relationship.to_entity_id,
                relationship_type=relationship.relationship_type,
                lod_rank=rank,
                source_community=1,
                target_community=1,
                intra_community=True,
            )
        )
    session.commit()
    session.refresh(projection)
    for source in (*entities, *relationships):
        session.refresh(source)
        session.expunge(source)
    return GraphFixture(projection, entities, relationships)


def _tool(session_factory, project: Project, user: User) -> TraverseOntologyTool:
    return TraverseOntologyTool(
        session_factory,
        project.id,
        user_id=user.id,
    )


def _grant_viewer(session: Session, project: Project, user: User) -> None:
    add_member(
        session,
        project_id=project.id,
        user_id=user.id,
        role="viewer",
    )
    session.commit()


def test_outbound_traversal_returns_shortest_path_and_workspace_subgraph(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _grant_viewer(db_session, project, normal_user)
    entities = (
        _entity(project, "Plant A", "facility"),
        _entity(project, "Supplier B", "organization"),
        _entity(project, "Product C", "product"),
    )
    graph = _seed_graph(
        db_session,
        project,
        entities=entities,
        edges=((0, 1, "depends_on"), (1, 2, "supplies")),
    )

    result = _tool(session_factory, project, normal_user)._execute_sync(
        {
            "start_entity_ids": [str(entities[0].id)],
            "target_entity_ids": [str(entities[2].id)],
            "direction": "outbound",
        }
    )

    assert "error" not in result, result
    assert result["paths"][0]["node_ids"] == [str(entity.id) for entity in entities]
    assert result["paths"][0]["hops"] == 2
    assert [step["traversal_direction"] for step in result["paths"][0]["steps"]] == [
        "outbound",
        "outbound",
    ]
    assert result["stats"] == {
        "visited_nodes": 3,
        "matched_targets": 1,
        "returned_paths": 1,
        "returned_nodes": 3,
        "returned_edges": 2,
    }
    assert result["truncation"] == {"truncated": False, "reasons": []}
    assert [node["id"] for node in result["workspace_payload"]["include_subgraph"]["nodes"]] == [
        str(entity.id) for entity in entities
    ]
    assert len(result["workspace_payload"]["include_subgraph"]["edges"]) == 2
    assert result["source_refs"][0]["id"] == str(graph.projection.id)

    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other Project",
        owner_id=admin_user.id,
    )
    # Its own administrator fills the other project; the person here has no role in it.
    with acting_as(admin_user, project.tenant_id):
        db_session.add(other_project)
        db_session.commit()
        cross_project_entity = _entity(other_project, "Hidden Other Node", "organization")
        db_session.add(cross_project_entity)
        db_session.commit()
        cross_project_id = cross_project_entity.id
    isolated = _tool(session_factory, project, normal_user)._execute_sync(
        {
            "start_entity_ids": [str(entities[0].id)],
            "target_entity_ids": [str(cross_project_id)],
        }
    )
    assert isolated["missing_target_entity_ids"] == [str(cross_project_id)]
    assert "Hidden Other Node" not in str(isolated)


def test_direction_type_and_relationship_filters_are_enforced(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    _grant_viewer(db_session, project, normal_user)
    entities = (
        _entity(project, "Plant", "facility"),
        _entity(project, "Brand", "brand"),
        _entity(project, "Customer", "organization"),
    )
    _seed_graph(
        db_session,
        project,
        entities=entities,
        edges=((0, 1, "produces"), (2, 1, "buys")),
    )
    tool = _tool(session_factory, project, normal_user)

    inbound = tool._execute_sync(
        {
            "start_entity_ids": [str(entities[1].id)],
            "target_entity_types": ["organization"],
            "relationship_types": ["buys"],
            "direction": "inbound",
        }
    )
    blocked = tool._execute_sync(
        {
            "start_entity_ids": [str(entities[1].id)],
            "target_entity_ids": [str(entities[2].id)],
            "relationship_types": ["produces"],
            "direction": "inbound",
        }
    )

    assert [path["end_entity_id"] for path in inbound["paths"]] == [str(entities[2].id)]
    assert inbound["paths"][0]["steps"][0]["traversal_direction"] == "inbound"
    assert blocked["paths"] == []
    assert blocked["unreachable_target_entity_ids"] == [str(entities[2].id)]


def test_multi_source_uses_shortest_root_and_reports_missing_starts(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    _grant_viewer(db_session, project, normal_user)
    entities = (
        _entity(project, "Long Root", "facility"),
        _entity(project, "Intermediate", "organization"),
        _entity(project, "Target", "product"),
        _entity(project, "Short Root", "facility"),
    )
    _seed_graph(
        db_session,
        project,
        entities=entities,
        edges=((0, 1, "links"), (1, 2, "links"), (3, 2, "links")),
    )
    missing_start = uuid.uuid4()

    result = _tool(session_factory, project, normal_user)._execute_sync(
        {
            "start_entity_ids": [
                str(entities[0].id),
                str(entities[3].id),
                str(missing_start),
            ],
            "target_entity_ids": [str(entities[2].id)],
            "direction": "outbound",
        }
    )

    assert result["paths"][0]["node_ids"] == [
        str(entities[3].id),
        str(entities[2].id),
    ]
    assert result["missing_start_entity_ids"] == [str(missing_start)]


def test_hop_and_result_limits_report_loss_explicitly(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    _grant_viewer(db_session, project, normal_user)
    entities = tuple(
        _entity(project, name, "organization") for name in ("Start", "First", "Second", "Third")
    )
    _seed_graph(
        db_session,
        project,
        entities=entities,
        edges=((0, 1, "links"), (0, 2, "links"), (1, 3, "links")),
    )
    tool = _tool(session_factory, project, normal_user)

    hop_limited = tool._execute_sync(
        {
            "start_entity_ids": [str(entities[0].id)],
            "target_entity_ids": [str(entities[3].id)],
            "max_hops": 1,
        }
    )
    result_limited = tool._execute_sync(
        {
            "start_entity_ids": [str(entities[0].id)],
            "target_entity_ids": [str(entities[1].id), str(entities[2].id)],
            "max_results": 1,
        }
    )

    assert hop_limited["unreachable_target_entity_ids"] == []
    assert hop_limited["indeterminate_target_entity_ids"] == [str(entities[3].id)]
    assert "max_hops" in hop_limited["truncation"]["reasons"]
    assert result_limited["stats"]["matched_targets"] == 2
    assert result_limited["stats"]["returned_paths"] == 1
    assert "max_results" in result_limited["truncation"]["reasons"]


def test_missing_unreachable_and_truncated_results_are_explicit(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    _grant_viewer(db_session, project, normal_user)
    entities = tuple(
        _entity(project, name, "organization")
        for name in ("Start", "First", "Second", "Disconnected")
    )
    _seed_graph(
        db_session,
        project,
        entities=entities,
        edges=((0, 1, "links"), (0, 2, "links")),
    )
    missing = uuid.uuid4()

    result = _tool(session_factory, project, normal_user)._execute_sync(
        {
            "start_entity_ids": [str(entities[0].id)],
            "target_entity_ids": [
                str(entities[1].id),
                str(entities[2].id),
                str(entities[3].id),
                str(missing),
            ],
            "max_nodes": 2,
            "max_results": 1,
        }
    )

    assert result["missing_target_entity_ids"] == [str(missing)]
    assert result["unreachable_target_entity_ids"] == []
    assert set(result["indeterminate_target_entity_ids"]) == {
        str(entities[2].id),
        str(entities[3].id),
    }
    assert result["stats"]["returned_paths"] == 1
    assert result["truncation"]["truncated"] is True
    assert "max_nodes" in result["truncation"]["reasons"]


def test_read_restricted_record_and_its_provenance_are_absent(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    _grant_viewer(db_session, project, normal_user)
    secret_source_id = uuid.uuid4()
    entities = (
        _entity(project, "Public Plant", "facility"),
        _entity(
            project,
            "Restricted Customer Name",
            "organization",
            source_asset_kind="document",
            source_asset_id=secret_source_id,
            source_locator={"secret_locator": "classified-page"},
        ),
    )
    graph = _seed_graph(
        db_session,
        project,
        entities=entities,
        edges=((0, 1, "secret_commitment"),),
        relationship_kwargs={
            "source_asset_kind": "document",
            "source_asset_id": secret_source_id,
            "source_locator": {"secret_locator": "classified-edge"},
        },
    )
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, entities[1].id, "staff")
    restrict_record(db_session, defined, "entity_relationships", graph.relationships[0].id, "staff")
    db_session.commit()
    reader = AccessPrincipal("user", str(normal_user.id))

    with principal_scope(reader):
        result = _tool(session_factory, project, normal_user)._execute_sync(
            {
                "start_entity_ids": [str(entities[0].id)],
                "target_entity_ids": [str(entities[1].id)],
                "direction": "outbound",
            }
        )
    serialized = str(result)
    assert result["paths"] == []
    assert result["missing_target_entity_ids"] == [str(entities[1].id)]
    assert "Restricted Customer Name" not in serialized
    assert "secret_commitment" not in serialized
    assert "classified-page" not in serialized
    assert "classified-edge" not in serialized
    assert str(secret_source_id) not in serialized

    grant_principal(db_session, defined, reader, "staff")
    with principal_scope(reader):
        granted = _tool(session_factory, project, normal_user)._execute_sync(
            {
                "start_entity_ids": [str(entities[0].id)],
                "target_entity_ids": [str(entities[1].id)],
                "direction": "outbound",
            }
        )
    assert granted["paths"][0]["steps"][0]["to"]["label"] == "Restricted Customer Name"


def test_missing_projection_and_project_access_fail_closed(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    inaccessible = _tool(session_factory, project, normal_user)._execute_sync(
        {"start_entity_ids": [str(uuid.uuid4())]}
    )
    _grant_viewer(db_session, project, normal_user)
    missing_projection = _tool(
        session_factory,
        project,
        normal_user,
    )._execute_sync({"start_entity_ids": [str(uuid.uuid4())]})
    missing_project = TraverseOntologyTool(
        session_factory,
        uuid.uuid4(),
        user_id=normal_user.id,
    )._execute_sync({"start_entity_ids": [str(uuid.uuid4())]})

    assert inaccessible["error"] == "Project not found or not accessible"
    assert "requires a fresh network graph projection" in missing_projection["error"]
    assert missing_projection["graph_projection"]["status"] == "missing"
    assert missing_project["error"] == "Project not found or not accessible"
