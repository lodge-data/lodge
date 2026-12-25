"""``get_entity_computed_values`` sends the same request as the TypeScript module."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest
from lodge_sdk import LodgeClient, OntologyRequestError

PROJECT = "a0000110-0000-4000-8000-000000000110"
ENTITY = "a0000147-0000-4000-8000-000000000147"


def _client(handler) -> LodgeClient:
    return LodgeClient(
        base_url="https://lodge.test", api_key="exk_1", transport=httpx.MockTransport(handler)
    )


def test_get_entity_computed_values_reads_one_entity_and_returns_the_body() -> None:
    seen: dict[str, object] = {}
    body = {
        "entity_id": ENTITY,
        "values": [{"property_name": "risk", "stale": True}],
        "stale_count": 1,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["query"] = parse_qs(request.url.query.decode())
        return httpx.Response(200, json=body)

    with _client(handler) as client:
        result = client.ontology(PROJECT).get_entity_computed_values(ENTITY, property_name="risk")

    assert seen["path"] == f"/api/ontology/entities/{ENTITY}/computed-values"
    assert seen["query"] == {"project_id": [PROJECT], "property_name": ["risk"]}
    assert result == body


def test_get_entity_computed_values_rejects_a_bad_entity_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    with _client(handler) as client, pytest.raises(OntologyRequestError):
        client.ontology(PROJECT).get_entity_computed_values("not-a-uuid")
