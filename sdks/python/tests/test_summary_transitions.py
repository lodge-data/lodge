"""The transitions projection: request shape and response passthrough, as in the TypeScript SDK."""

from __future__ import annotations

import json

import httpx
import pytest
from lodge_sdk import LodgeClient, OntologyRequestError

PROJECT = "a0000110-0000-4000-8000-000000000110"
WINDOWS = [
    {"key": "s1", "start": "2024-08-01T00:00:00Z", "end": "2025-07-31T23:59:59Z"},
    {"key": "s2", "start": "2025-08-01T00:00:00Z", "end": "2026-07-31T23:59:59Z"},
]
TRANSITIONS = {
    "dimension": "team",
    "sequence": {"start": "first_game", "end": "last_game"},
    "values": ["share"],
    "order_by": "end",
    "count_by": [{"field": "share", "bins": [{"key": "high", "gte": 0.1}, {"key": "low"}]}],
    "rows": "moves",
    "limit": 500,
    "cursor": "1.0.a0000147-0000-4000-8000-000000000147.0",
}
RESPONSE = {
    "summaries_complete": True,
    "has_more": False,
    "next_cursor": None,
    "items": [],
    "summary_index": {"measures": {}, "windows": [], "available_windows": []},
    "summary_transitions": {"dimension": "team", "rows": [], "has_more": False},
    "summary_projection": {"status": "current", "fresh": True, "revision": "r1"},
}


def _client(handler) -> LodgeClient:
    return LodgeClient(
        base_url="https://lodge.test", api_key="exk_1", transport=httpx.MockTransport(handler)
    )


def _summary(transitions) -> dict:
    return {
        "start": "2024-08-01T00:00:00Z",
        "end": "2026-07-31T23:59:59Z",
        "anchor_property": "season",
        "group_by": ["team"],
        "windows": WINDOWS,
        "projection": {"transitions": transitions},
    }


def test_transitions_are_sent_as_requested_and_returned_unchanged() -> None:
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=RESPONSE)

    with _client(handler) as client:
        result = client.ontology(PROJECT).query_entities_time_series_summary(
            entity_type="person",
            property_names=["team", "season", "share", "first_game", "last_game"],
            history_summary=_summary(TRANSITIONS),
        )

    assert bodies[0]["history_summary"]["projection"] == {
        "measures": [],
        "transitions": TRANSITIONS,
    }
    assert result["summary_transitions"] == RESPONSE["summary_transitions"]
    assert result["summary_projection"]["revision"] == "r1"


@pytest.mark.parametrize(
    "transitions",
    [
        {"values": ["share"]},
        {"dimension": "team", "rows": "some"},
        {"dimension": "team", "limit": 0},
        {"dimension": "team", "order": "end"},
        {"dimension": "team", "sequence": {"start": "a"}},
        {"dimension": "team", "count_by": [{"field": "x", "bins": [{"key": "k", "lt": "1"}]}]},
        {"dimension": "team", "count_by": [{"field": "x", "change": "yes"}]},
    ],
)
def test_malformed_transitions_are_refused_before_any_request(transitions) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    with _client(handler) as client, pytest.raises(OntologyRequestError):
        client.ontology(PROJECT).query_entities_time_series_summary(
            entity_type="person", property_names=["team"], history_summary=_summary(transitions)
        )
