"""Relationship traversal: depth, cycles, caps, direction and type filters on real SQL."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.integration.ontology.relationship_traverse_support import (
    add_edge,
    add_entity,
    build_chain,
    edge_ids,
    entity_names,
    traverse,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_walks_out_to_the_requested_depth_and_reports_what_lies_beyond(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities, edges = build_chain(db_session, project, ["A", "B", "C", "D"])

    shallow = traverse(admin_client, project, [entities[0]], max_depth=2).json()
    deep = traverse(admin_client, project, [entities[0]], max_depth=3).json()

    assert set(edge_ids(shallow)) == {str(edges[0].id), str(edges[1].id)}
    assert shallow["depth_reached"] == 2
    assert shallow["truncated"] is True
    assert shallow["truncated_reason"] == "max_depth"
    assert entity_names(shallow) == ["A", "B", "C"]
    assert [entity["depth"] for entity in shallow["entities"]] == [0, 1, 2]
    assert set(edge_ids(deep)) == {str(edge.id) for edge in edges}
    assert deep["depth_reached"] == 3
    assert deep["truncated"] is False
    assert deep["truncated_reason"] is None


def test_each_edge_carries_the_hop_that_found_it(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities, edges = build_chain(db_session, project, ["A", "B", "C"])

    body = traverse(admin_client, project, [entities[0]]).json()

    assert {edge["id"]: edge["depth"] for edge in body["edges"]} == {
        str(edges[0].id): 1,
        str(edges[1].id): 2,
    }
    first = body["edges"][0]
    assert first["relationship_type"] == "mentored"
    assert first["from_entity"]["name"] == "A"
    assert first["to_entity"]["name"] == "B"


def test_in_direction_walks_toward_the_sources(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities, edges = build_chain(db_session, project, ["A", "B", "C", "D"])

    body = traverse(admin_client, project, [entities[3]], direction="in", max_depth=8).json()

    assert entity_names(body) == ["D", "C", "B", "A"]
    assert set(edge_ids(body)) == {str(edge.id) for edge in edges}
    assert body["depth_reached"] == 3


def test_out_direction_does_not_walk_toward_the_sources(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities, _ = build_chain(db_session, project, ["A", "B", "C"])

    body = traverse(admin_client, project, [entities[2]], direction="out").json()

    assert body["edges"] == []
    assert entity_names(body) == ["C"]
    assert body["depth_reached"] == 0
    assert body["truncated"] is False


def test_both_directions_reach_the_whole_connected_lineage(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities, edges = build_chain(db_session, project, ["A", "B", "C", "D"])

    body = traverse(admin_client, project, [entities[1]], direction="both", max_depth=8).json()

    assert set(entity_names(body)) == {"A", "B", "C", "D"}
    assert set(edge_ids(body)) == {str(edge.id) for edge in edges}
    depths = {entity["canonical_name"]: entity["depth"] for entity in body["entities"]}
    assert depths == {"B": 0, "A": 1, "C": 1, "D": 2}


def test_a_cycle_is_walked_once_and_every_edge_and_entity_appears_once(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities, edges = build_chain(db_session, project, ["A", "B", "C"])
    closing = add_edge(db_session, project, entities[2], entities[0])
    db_session.commit()

    body = traverse(admin_client, project, [entities[0]], max_depth=8).json()

    assert sorted(edge_ids(body)) == sorted(str(edge.id) for edge in [*edges, closing])
    assert sorted(entity_names(body)) == ["A", "B", "C"]
    assert body["truncated"] is False
    assert body["depth_reached"] == 3


def test_a_diamond_returns_the_shared_descendant_and_both_edges_to_it_once(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    root, left, right, leaf = (add_entity(db_session, project, name) for name in "RLXF")
    edges = [
        add_edge(db_session, project, root, left),
        add_edge(db_session, project, root, right),
        add_edge(db_session, project, left, leaf),
        add_edge(db_session, project, right, leaf),
    ]
    db_session.commit()

    body = traverse(admin_client, project, [root], max_depth=4).json()

    assert sorted(edge_ids(body)) == sorted(str(edge.id) for edge in edges)
    assert sorted(entity_names(body)) == ["F", "L", "R", "X"]


def test_the_edge_cap_truncates_and_says_so(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    root = add_entity(db_session, project, "Root")
    for index in range(5):
        add_edge(db_session, project, root, add_entity(db_session, project, f"Child {index}"))
    db_session.commit()

    capped = traverse(admin_client, project, [root], max_edges=3).json()
    again = traverse(admin_client, project, [root], max_edges=3).json()
    exact = traverse(admin_client, project, [root], max_edges=5).json()

    assert len(capped["edges"]) == 3
    assert capped["truncated"] is True
    assert capped["truncated_reason"] == "max_edges"
    assert capped["depth_reached"] == 1
    assert edge_ids(again) == edge_ids(capped)
    assert len(capped["entities"]) == 4
    assert len(exact["edges"]) == 5
    assert exact["truncated"] is False


def test_the_cap_applies_across_depths(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities, _ = build_chain(db_session, project, ["A", "B", "C", "D", "E"])

    body = traverse(admin_client, project, [entities[0]], max_edges=3, max_depth=8).json()

    assert len(body["edges"]) == 3
    assert body["truncated"] is True
    assert body["truncated_reason"] == "max_edges"
    assert body["depth_reached"] == 3
    assert entity_names(body) == ["A", "B", "C", "D"]


def test_only_allowlisted_relationship_types_are_walked(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    ada, bo, cy, dee = (
        add_entity(db_session, project, name) for name in ("Ada", "Bo", "Cy", "Dee")
    )
    mentored = add_edge(db_session, project, ada, bo, "mentored")
    coached = add_edge(db_session, project, bo, cy, "coached_under")
    add_edge(db_session, project, cy, dee, "friends_with")
    db_session.commit()

    one = traverse(admin_client, project, [ada], max_depth=5).json()
    two = traverse(
        admin_client,
        project,
        [ada],
        relationship_types=["mentored", "coached_under"],
        max_depth=5,
    ).json()

    assert edge_ids(one) == [str(mentored.id)]
    assert set(edge_ids(two)) == {str(mentored.id), str(coached.id)}
    assert {edge["relationship_type"] for edge in two["edges"]} == {"mentored", "coached_under"}


def test_a_team_between_coaches_is_walked_when_entity_types_allow_it(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    head = add_entity(db_session, project, "Head", entity_type="coach")
    team = add_entity(db_session, project, "Badgers", entity_type="team")
    assistant = add_entity(db_session, project, "Assistant", entity_type="coach")
    add_edge(db_session, project, head, team, "coaches_team")
    add_edge(db_session, project, assistant, team, "coaches_team")
    db_session.commit()

    both_types = traverse(
        admin_client,
        project,
        [head],
        relationship_types=["coaches_team"],
        direction="both",
        entity_types=["coach", "team"],
    ).json()
    coaches_only = traverse(
        admin_client,
        project,
        [head],
        relationship_types=["coaches_team"],
        direction="both",
        entity_types=["coach"],
    ).json()

    assert sorted(entity_names(both_types)) == ["Assistant", "Badgers", "Head"]
    assert len(both_types["edges"]) == 2
    assert coaches_only["edges"] == []
    assert entity_names(coaches_only) == ["Head"]


def test_a_start_entity_outside_the_entity_type_filter_is_not_walked(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    team = add_entity(db_session, project, "Badgers", entity_type="team")
    coach = add_entity(db_session, project, "Head", entity_type="coach")
    add_edge(db_session, project, coach, team, "coaches_team")
    db_session.commit()

    body = traverse(
        admin_client,
        project,
        [team],
        relationship_types=["coaches_team"],
        direction="in",
        entity_types=["coach"],
    ).json()

    assert body["start_entity_ids"] == []
    assert body["edges"] == []
    assert body["entities"] == []


def test_entities_can_be_left_out_of_the_response(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities, edges = build_chain(db_session, project, ["A", "B"])

    body = traverse(admin_client, project, [entities[0]], include_entities=False).json()

    assert body["entities"] == []
    assert edge_ids(body) == [str(edges[0].id)]


def test_full_view_carries_the_batch_edge_shape_with_properties(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    ada, bo = add_entity(db_session, project, "Ada"), add_entity(db_session, project, "Bo")
    add_edge(db_session, project, ada, bo, properties={"since": 1999})
    db_session.commit()

    full = traverse(admin_client, project, [ada], view="full").json()
    summary = traverse(admin_client, project, [ada], view="summary").json()
    batch = admin_client.post(
        "/api/ontology/entities/relationships/batch",
        params={"project_id": str(project.id)},
        json={"entity_ids": [str(ada.id)]},
    ).json()["items"][0]["relationships"][0]

    row = full["edges"][0]
    assert row["properties"] == {"since": 1999}
    assert row["from_entity_id"] == batch["from_entity_id"]
    assert row["to_entity_id"] == batch["to_entity_id"]
    assert row["from_entity"] == batch["from_entity"]
    assert "properties" not in summary["edges"][0]
    assert "evidence" in row


def test_many_starts_share_one_walk(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    first = build_chain(db_session, project, ["A", "B"])[0][0]
    other = build_chain(db_session, project, ["X", "Y"])[0][0]

    body = traverse(admin_client, project, [first, other]).json()

    assert sorted(entity_names(body)) == ["A", "B", "X", "Y"]
    assert body["start_entity_ids"] == [str(first.id), str(other.id)]


def test_a_walk_costs_one_edge_statement_per_depth_not_per_entity(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    root = add_entity(db_session, project, "Root")
    children = [add_entity(db_session, project, f"Child {index}") for index in range(25)]
    for child in children:
        add_edge(db_session, project, root, child)
        add_edge(
            db_session,
            project,
            child,
            add_entity(db_session, project, f"{child.canonical_name} kid"),
        )
    db_session.commit()
    statements: list[str] = []

    def record(connection, cursor, statement, parameters, context, executemany) -> None:
        if "eligible_relationships" in statement:
            statements.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    try:
        body = traverse(admin_client, project, [root], max_depth=2).json()
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert len(body["edges"]) == 50
    # Two depths, plus the probe that decides whether the last frontier leads on
    # (max_depth truncation): three statements for 51 entities, not fifty-one.
    assert len(statements) == 3


def test_request_bounds_are_enforced(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    entities, _ = build_chain(db_session, project, ["A", "B"])

    for override in (
        {"max_depth": 0},
        {"max_depth": 9},
        {"max_edges": 0},
        {"max_edges": 5_001},
        {"relationship_types": []},
        {"direction": "sideways"},
        {"valid_from": "2024-01-01T00:00:00Z"},
    ):
        assert traverse(admin_client, project, [entities[0]], **override).status_code == 422, (
            override
        )
    assert traverse(admin_client, project, []).status_code == 422
    assert (
        traverse(admin_client, project, [entities[0]], max_depth=8, max_edges=5_000).status_code
        == 200
    )


def test_valid_time_filters_the_walk(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    from datetime import UTC, datetime

    ada, bo, cy = (add_entity(db_session, project, name) for name in ("Ada", "Bo", "Cy"))
    old = add_edge(db_session, project, ada, bo)
    old.valid_from = datetime(2000, 1, 1, tzinfo=UTC)
    old.valid_to = datetime(2005, 1, 1, tzinfo=UTC)
    recent = add_edge(db_session, project, ada, cy)
    recent.valid_from = datetime(2010, 1, 1, tzinfo=UTC)
    db_session.commit()

    in_2003 = traverse(admin_client, project, [ada], valid_at="2003-06-01T00:00:00Z").json()
    in_2012 = traverse(admin_client, project, [ada], valid_at="2012-06-01T00:00:00Z").json()

    assert edge_ids(in_2003) == [str(old.id)]
    assert edge_ids(in_2012) == [str(recent.id)]
