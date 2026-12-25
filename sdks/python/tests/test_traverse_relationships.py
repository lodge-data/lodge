"""traverse_relationships builds the TypeScript module's request and result shape."""

from __future__ import annotations

import json
from urllib.parse import parse_qs

import httpx
import pytest
from lodge_sdk import LodgeClient, OntologyRequestError

PROJECT = "a0000110-0000-4000-8000-000000000110"
START = "a0000147-0000-4000-8000-000000000147"
OTHER = "a0000142-0000-4000-8000-000000000142"


def _client(handler) -> LodgeClient:
    return LodgeClient(
        base_url="https://lodge.test", api_key="exk_1", transport=httpx.MockTransport(handler)
    )


def _answer(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "start_entity_ids": [START],
            "edges": [{"id": "e1", "relationship_type": "mentored", "depth": 1}],
            "entities": [
                {"id": START, "entity_type": "coach", "canonical_name": "Ada", "depth": 0},
                {"id": OTHER, "entity_type": "coach", "canonical_name": "Bo", "depth": 1},
            ],
            "depth_reached": 1,
            "truncated": True,
            "truncated_reason": "max_edges",
        },
    )


def test_one_request_carries_the_whole_walk_and_returns_its_shape() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _answer(request)

    with _client(handler) as client:
        walk = client.ontology(PROJECT).traverse_relationships(
            [START],
            relationship_types=["mentored"],
            direction="both",
            max_depth=4,
            max_edges=200,
            entity_types=["coach"],
            view="summary",
            valid_at="2024-01-01T00:00:00Z",
        )

    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert seen[0].url.path == "/api/ontology/relationships/traverse"
    assert parse_qs(seen[0].url.query.decode()) == {"project_id": [PROJECT]}
    assert json.loads(seen[0].content) == {
        "start_entity_ids": [START],
        "relationship_types": ["mentored"],
        "direction": "both",
        "max_depth": 4,
        "max_edges": 200,
        "entity_types": ["coach"],
        "view": "summary",
        "valid_at": "2024-01-01T00:00:00Z",
    }
    assert walk["edges"][0]["depth"] == 1
    assert walk["entities"][1] == {
        "id": OTHER,
        "entity_type": "coach",
        "canonical_name": "Bo",
        "depth": 1,
    }
    assert walk["depth_reached"] == 1
    assert walk["truncated"] is True
    assert walk["truncated_reason"] == "max_edges"


def test_unset_options_are_left_to_the_server_defaults() -> None:
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return _answer(request)

    with _client(handler) as client:
        client.ontology(PROJECT).traverse_relationships(
            [START], relationship_types=["mentored", "coached_under"], include_entities=False
        )

    assert bodies == [
        {
            "start_entity_ids": [START],
            "relationship_types": ["mentored", "coached_under"],
            "include_entities": False,
        }
    ]


@pytest.mark.parametrize(
    "arguments",
    [
        {"start_entity_ids": [], "relationship_types": ["a"]},
        {"start_entity_ids": ["nope"], "relationship_types": ["a"]},
        {"start_entity_ids": [START], "relationship_types": []},
        {"start_entity_ids": [START], "relationship_types": ["a"], "direction": "sideways"},
        {"start_entity_ids": [START], "relationship_types": ["a"], "max_depth": 0},
        {"start_entity_ids": [START], "relationship_types": ["a"], "include_entities": "yes"},
    ],
)
def test_malformed_arguments_are_rejected_before_any_request(arguments: dict) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request may be sent")

    with _client(handler) as client:
        starts = arguments.pop("start_entity_ids")
        with pytest.raises(OntologyRequestError):
            client.ontology(PROJECT).traverse_relationships(starts, **arguments)
