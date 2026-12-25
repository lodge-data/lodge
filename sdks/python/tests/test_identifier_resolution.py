"""resolve_identifiers builds the TypeScript module's request and returns the parsed answer."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from lodge_sdk import LodgeClient, OntologyRequestError

PROJECT = "a0000110-0000-4000-8000-000000000110"
SURVIVOR = "a0000116-0000-4000-8000-000000000116"
MEMBER = "a0000121-0000-4000-8000-000000000121"


def _client(handler) -> LodgeClient:
    return LodgeClient(
        base_url="https://lodge.test", api_key="exk_1", transport=httpx.MockTransport(handler)
    )


def test_a_merged_away_identifier_resolves_to_the_survivor() -> None:
    seen: dict[str, Any] = {}
    answer = {
        "namespace": "court_metrics_team_id",
        "entity_type": "team",
        "items": [
            {
                "value": "103361",
                "normalized_value": "103361",
                "status": "resolved",
                "reason": None,
                "matches": [
                    {
                        "entity_id": SURVIVOR,
                        "entity_type": "team",
                        "canonical_name": "Bob Jones University men basketball",
                        "matched_via": "merged_member",
                        "merged_member_ids": [MEMBER],
                    }
                ],
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["query"] = parse_qs(request.url.query.decode())
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=answer)

    with _client(handler) as client:
        result = client.ontology(PROJECT).resolve_identifiers(
            "court_metrics_team_id", [103361], entity_type="team"
        )

    assert seen["method"] == "POST"
    assert seen["path"] == "/api/ontology/identifiers/resolve"
    assert seen["query"] == {"project_id": [PROJECT]}
    assert seen["body"] == {
        "namespace": "court_metrics_team_id",
        "values": ["103361"],
        "entity_type": "team",
    }
    assert result == answer
    match = result["items"][0]["matches"][0]
    assert match["entity_id"] == SURVIVOR
    assert match["matched_via"] == "merged_member"


def test_malformed_arguments_are_refused_before_any_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    with _client(handler) as client:
        reads = client.ontology(PROJECT)
        with pytest.raises(OntologyRequestError):
            reads.resolve_identifiers("", ["1"])
        with pytest.raises(OntologyRequestError):
            reads.resolve_identifiers("ns", [])
        with pytest.raises(OntologyRequestError):
            reads.resolve_identifiers("ns", "103361")
        with pytest.raises(OntologyRequestError):
            reads.resolve_identifiers("ns", [""])
        with pytest.raises(OntologyRequestError):
            reads.resolve_identifiers("ns", [True])
