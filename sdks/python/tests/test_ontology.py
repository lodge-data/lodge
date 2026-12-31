"""The ontology reads build the same requests and shapes as the TypeScript module."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from lodge_sdk import LodgeClient, OntologyReads, OntologyRequestError

PROJECT = "a0000110-0000-4000-8000-000000000110"
ENTITY = "a0000147-0000-4000-8000-000000000147"


def _client(handler) -> LodgeClient:
    return LodgeClient(
        base_url="https://lodge.test", api_key="exk_1", transport=httpx.MockTransport(handler)
    )


def test_list_entities_sends_ordering_projection_and_returns_the_page() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["query"] = parse_qs(request.url.query.decode())
        return httpx.Response(
            200,
            json={
                "items": [{"id": ENTITY}],
                "limit": 500,
                "requested_limit": 600,
                "effective_limit": 500,
                "has_more": True,
                "next_cursor": "abc",
                "total": 9,
            },
        )

    with _client(handler) as client:
        reads = client.ontology(PROJECT)
        assert isinstance(reads, OntologyReads)
        page = reads.list_entities(
            entity_type="player_season",
            order_by="rating:desc",
            fields=["rating", "position"],
            snapshot_as_of="2025-02-01T00:00:00Z",
            snapshot_fields=["rating"],
            relationship_limit=2,
            limit=600,
            include_total=True,
        )
    assert seen["path"] == "/api/ontology/entities/page"
    assert seen["query"] == {
        "project_id": [PROJECT],
        "entity_type": ["player_season"],
        "order_by": ["rating:desc"],
        "fields": ["rating", "position"],
        "snapshot_as_of": ["2025-02-01T00:00:00Z"],
        "snapshot_fields": ["rating"],
        "relationship_limit": ["2"],
        "limit": ["600"],
        "include_total": ["true"],
    }
    assert page == {
        "items": [{"id": ENTITY}],
        "limit": 500,
        "requested_limit": 600,
        "effective_limit": 500,
        "offset": 0,
        "has_more": True,
        "next_cursor": "abc",
        "next_offset": 1,
        "total": 9,
    }


def test_iter_entities_follows_cursors_to_the_end() -> None:
    cursors: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        cursor = query.get("cursor", [None])[0]
        cursors.append(cursor)
        if cursor is None:
            return httpx.Response(
                200, json={"items": [{"id": "a"}], "has_more": True, "next_cursor": "c2"}
            )
        return httpx.Response(
            200, json={"items": [{"id": "b"}], "has_more": False, "next_cursor": None}
        )

    with _client(handler) as client:
        rows = list(
            client.ontology(PROJECT).iter_entities(entity_type="team", view="summary", limit=1000)
        )
    assert [row["id"] for row in rows] == ["a", "b"]
    assert cursors == [None, "c2"]


def test_a_large_page_of_whole_records_is_read_in_parts() -> None:
    asked: list[dict[str, list[str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        query = parse_qs(request.url.query.decode())
        asked.append(query)
        limit = int(query["limit"][0])
        assert limit <= 200
        start = int(query.get("cursor", query.get("offset", ["0"]))[0])
        end = min(450, start + limit)
        return httpx.Response(
            200,
            json={
                "items": [{"id": f"r{index}"} for index in range(start, end)],
                "has_more": end < 450,
                "next_cursor": str(end) if end < 450 else None,
                "total": 450 if "include_total" in query else None,
            },
        )

    with _client(handler) as client:
        page = client.ontology(PROJECT).list_entities(
            entity_type="pen", fields=[], limit=1000, include_total=True
        )
    assert [row["id"] for row in page["items"]] == [f"r{index}" for index in range(450)]
    assert (page["has_more"], page["total"], page["effective_limit"]) == (False, 450, 1000)
    assert len(asked) == 3


def test_batch_reads_post_bounded_bodies() -> None:
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        assert parse_qs(request.url.query.decode())["project_id"] == [PROJECT]
        if request.url.path.endswith("/relationships/batch"):
            return httpx.Response(
                200,
                json={
                    "valid_at": None,
                    "valid_from": "2024-01-01T00:00:00Z",
                    "valid_to": "2024-12-31T00:00:00Z",
                    "items": [
                        {
                            "entity_id": ENTITY,
                            "relationships": [{"id": "r1"}],
                            "relationships_window": {"total": 2, "has_more": True},
                        }
                    ],
                },
            )
        if request.url.path.endswith("/timeseries-snapshot/batch"):
            return httpx.Response(
                200,
                json={
                    "as_of": "2025-11-01T00:00:00Z",
                    "items": [{"entity_id": ENTITY, "values": []}],
                },
            )
        return httpx.Response(200, json={"items": [{"id": ENTITY, "properties": {"rating": 0.5}}]})

    with _client(handler) as client:
        reads = client.ontology(PROJECT)
        rows = reads.get_entities([ENTITY], fields=["rating"])
        relationships = reads.get_entities_relationships(
            [ENTITY],
            relationship_type="played_for",
            valid_from="2024-01-01T00:00:00Z",
            valid_to="2024-12-31T00:00:00Z",
            limit_per_entity=1,
            view="summary",
        )
        snapshot = reads.get_entities_time_series_snapshot(
            [ENTITY], as_of="2025-11-01T00:00:00Z", property_names=["points"]
        )
    assert rows == [{"id": ENTITY, "properties": {"rating": 0.5}}]
    assert bodies[0] == {
        "entity_ids": [ENTITY],
        "fields": ["rating"],
        "view": "full",
        "include_all": False,
    }
    assert bodies[1] == {
        "entity_ids": [ENTITY],
        "relationship_type": "played_for",
        "valid_at": None,
        "valid_from": "2024-01-01T00:00:00Z",
        "valid_to": "2024-12-31T00:00:00Z",
        "limit_per_entity": 1,
        "view": "summary",
    }
    assert bodies[2] == {
        "entity_ids": [ENTITY],
        "as_of": "2025-11-01T00:00:00Z",
        "property_names": ["points"],
    }
    assert relationships["items"] == [
        {"entity_id": ENTITY, "items": [{"id": "r1"}], "total": 2, "has_more": True}
    ]
    assert snapshot == {
        "as_of": "2025-11-01T00:00:00Z",
        "items": [{"entity_id": ENTITY, "values": []}],
    }


def test_grouped_summary_preserves_completeness_and_window() -> None:
    summary = {"group": {}, "observation_count": 2, "values": {"points": {"sum": 30}}}
    options = {
        "start": "2025-01-01T00:00:00Z",
        "end": "2025-03-01T00:00:00Z",
        "anchor_property": "points",
        "group_by": [],
        "timestamp_mode": "bounds",
        "include_source_refs": False,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["history_summary"] == options
        assert body["include_snapshot"] is False
        return httpx.Response(
            200,
            json={
                "summaries_complete": True,
                "items": [{"entity_id": ENTITY, "summaries": [summary]}],
            },
        )

    with _client(handler) as client:
        result = client.ontology(PROJECT).get_entities_time_series_snapshot(
            [ENTITY],
            as_of=options["end"],
            property_names=["points"],
            include_snapshot=False,
            history_summary=options,
        )
    assert result["summaries_complete"] is True
    assert result["items"][0]["summaries"] == [summary]
    assert result["items"][0]["values"] == []
    assert "histories" not in result["items"][0]


def test_summary_cohort_serializes_filters_and_compact_options() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["entity_ids"] == []
        assert body["cohort"] == {
            "entity_type": "person",
            "prop": ["gender:eq:MALE"],
            "group_filters": {"teammarket": ["Wisconsin"]},
            "fields": ["fullname"],
            "limit": 10_000,
            "cursor": None,
        }
        assert body["history_summary"]["timestamp_mode"] == "none"
        assert body["history_summary"]["include_source_refs"] is False
        assert body["history_summary"]["value_fields"] == ["numeric_count", "sum", "last"]
        assert body["history_summary"]["windows"] == [
            {
                "key": "2025-26",
                "start": "2025-08-01T00:00:00Z",
                "end": "2026-07-31T23:59:59Z",
            }
        ]
        return httpx.Response(
            200,
            json={
                "summaries_complete": True,
                "has_more": False,
                "next_cursor": None,
                "requested_limit": 10_000,
                "effective_limit": 8_333,
                "items": [],
            },
        )

    with _client(handler) as client:
        result = client.ontology(PROJECT).query_entities_time_series_summary(
            entity_type="person",
            prop=["gender:eq:MALE"],
            group_filters={"teammarket": ["Wisconsin"]},
            fields=["fullname"],
            property_names=["gp", "teammarket"],
            limit=10_000,
            history_summary={
                "start": "2025-08-01T00:00:00Z",
                "end": "2026-07-31T23:59:59Z",
                "anchor_property": "gp",
                "group_by": ["teammarket"],
                "timestamp_mode": "none",
                "include_source_refs": False,
                "value_fields": ["numeric_count", "sum", "last"],
                "windows": [
                    {
                        "key": "2025-26",
                        "start": "2025-08-01T00:00:00Z",
                        "end": "2026-07-31T23:59:59Z",
                    }
                ],
            },
        )
    assert result["summaries_complete"] is True
    assert result["has_more"] is False
    assert result["requested_limit"] == 10_000
    assert result["effective_limit"] == 8_333


def test_resolve_entities_returns_a_ref_for_every_requested_id() -> None:
    merged = "aaaaaaaa-0f30-4ad0-896a-0762bb6da283"
    deleted = "bbbbbbbb-0f30-4ad0-896a-0762bb6da283"
    bodies: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "items": [{"id": ENTITY}],
                "refs": [
                    {"requested_id": merged, "status": "redirect", "entity_id": ENTITY},
                    {
                        "requested_id": deleted,
                        "status": "tombstone",
                        "reason": "branch_purged",
                        "successor_id": None,
                        "deleted_at": "2026-11-02T00:00:00Z",
                    },
                ],
            },
        )

    with _client(handler) as client:
        reads = client.ontology(PROJECT)
        resolved = reads.resolve_entities([merged, deleted])
        rows = reads.get_entities([merged, deleted])
    assert bodies[0]["entity_ids"] == [merged, deleted]
    assert [ref["status"] for ref in resolved["refs"]] == ["redirect", "tombstone"]
    assert resolved["items"] == [{"id": ENTITY}]
    assert rows == [{"id": ENTITY}]


def test_a_deleted_entity_raises_with_the_tombstone() -> None:
    from lodge_sdk import ApiError

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            410,
            json={
                "detail": {
                    "code": "entity_deleted",
                    "message": "Entity was deleted",
                    "requested_id": ENTITY,
                    "reason": "branch_purged",
                    "successor_id": None,
                    "deleted_at": "2026-11-02T00:00:00Z",
                }
            },
        )

    with _client(handler) as client:
        with pytest.raises(ApiError) as raised:
            client.ontology(PROJECT).get_entity(ENTITY)
    assert (raised.value.status, raised.value.code) == (410, "entity_deleted")
    assert raised.value.body["detail"]["reason"] == "branch_purged"


def test_options_are_validated_before_any_request() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    with _client(handler) as client:
        reads = client.ontology(PROJECT)
        with pytest.raises(OntologyRequestError):
            reads.list_entities(limit=0)
        with pytest.raises(OntologyRequestError):
            reads.list_entities(cursor="abc", offset=3)
        with pytest.raises(OntologyRequestError):
            reads.get_entities(["nope"])
        with pytest.raises(OntologyRequestError):
            reads.get_entity_time_series(
                ENTITY, "points", start="2025-01-01", end="2025-02-01", granularity="week"
            )
        with pytest.raises(OntologyRequestError):
            reads.get_entities_time_series_snapshot(
                [ENTITY], as_of="2025-11-01", include_snapshot=False
            )
        with pytest.raises(OntologyRequestError):
            client.ontology("")


def test_get_entity_facets_can_skip_observed_value_aggregates() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["query"] = parse_qs(request.url.query.decode())
        return httpx.Response(200, json={"entity_types": [], "filterable_properties": []})

    with _client(handler) as client:
        client.ontology(PROJECT).get_entity_facets(
            include_all=True, include_property_stats=False, include_properties=False
        )

    assert seen["path"] == "/api/ontology/entities/facets"
    assert seen["query"] == {
        "project_id": [PROJECT],
        "include_all": ["true"],
        "include_property_stats": ["false"],
        "include_properties": ["false"],
    }


def _columnar_response() -> dict[str, Any]:
    return {
        "as_of": "2026-07-31T23:59:59Z",
        "summaries_complete": True,
        "has_more": False,
        "next_cursor": None,
        "requested_limit": 1000,
        "effective_limit": 1000,
        "summary_format": {
            "version": 3,
            "group_by": ["team"],
            "groups": [["A"], ["B"]],
            "property_names": ["season", "pts", "name", "rare"],
            "value_fields": ["numeric_count", "sum", "first", "last"],
            "timestamps": ["2025-11-01T00:00:00+00:00"],
            "windows": ["2025-26"],
        },
        "items": [
            {
                "entity_id": "e1",
                "entity": {"canonical_name": "Ada"},
                "values": [],
                "summaries": [
                    [0, 1, 1, [0], ["2025-26", 11, "x", None]],
                    [0, 0, 3, [0], [None, [3, 36, 11, 13], None, 2.5]],
                ],
            }
        ],
    }


_COLUMNAR_SUMMARY = {
    "start": "2025-08-01T00:00:00Z",
    "end": "2026-07-31T23:59:59Z",
    "anchor_property": "season",
    "group_by": ["team"],
    "wire_format": "compact",
    "value_fields": ["numeric_count", "sum", "first", "last"],
    "windows": [{"key": "2025-26", "start": "2025-08-01T00:00:00Z", "end": "2026-07-31T23:59:59Z"}],
}


def test_columnar_summaries_decode_to_the_ordinary_objects() -> None:
    sent: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sent.update(json.loads(request.content))
        return httpx.Response(200, json=_columnar_response())

    with _client(handler) as client:
        result = client.ontology(PROJECT).query_entities_time_series_summary(
            entity_type="person",
            property_names=["season", "pts", "name", "rare"],
            history_summary=_COLUMNAR_SUMMARY,
        )

    assert sent["history_summary"]["wire_format"] == "columnar"
    assert result["items"][0]["entity"] == {"canonical_name": "Ada"}
    assert result["items"][0]["summaries"] == [
        {
            "window": "2025-26",
            "group": {"team": "B"},
            "observation_count": 1,
            "timestamps": ["2025-11-01T00:00:00+00:00"],
            "values": {
                "season": {"numeric_count": 0, "sum": None, "first": "2025-26", "last": "2025-26"},
                "pts": {"numeric_count": 1, "sum": 11, "first": 11, "last": 11},
                "name": {"numeric_count": 0, "sum": None, "first": "x", "last": "x"},
            },
        },
        {
            "window": "2025-26",
            "group": {"team": "A"},
            "observation_count": 3,
            "timestamps": ["2025-11-01T00:00:00+00:00"],
            "values": {
                "pts": {"numeric_count": 3, "sum": 36, "first": 11, "last": 13},
                "rare": {"numeric_count": 1, "sum": 2.5, "first": 2.5, "last": 2.5},
            },
        },
    ]


def test_malformed_columnar_summary_is_rejected() -> None:
    body = _columnar_response()
    body["items"][0]["summaries"] = [[0, 9, 1, [0], [None, None, None, None]]]

    with _client(lambda request: httpx.Response(200, json=body)) as client:
        with pytest.raises(OntologyRequestError):
            client.ontology(PROJECT).query_entities_time_series_summary(
                entity_type="person",
                property_names=["season"],
                history_summary=_COLUMNAR_SUMMARY,
            )


def test_get_ontology_catalog_reads_every_readable_projects_types() -> None:
    paths: list[str] = []
    body = {
        "projects": [
            {
                "project_id": PROJECT,
                "project_name": "Sports",
                "entity_types": [{"name": "athlete", "entity_count": 2, "properties": []}],
                "relationship_types": [],
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(str(request.url))
        return httpx.Response(200, json=body)

    with _client(handler) as client:
        catalog = client.ontology(PROJECT).get_ontology_catalog()
    assert catalog == body
    # The catalog spans projects, so the request names none.
    assert paths[0].endswith("/api/ontology/catalog")


def test_get_entity_document_citations_reads_the_project_scoped_citations() -> None:
    seen: dict[str, object] = {}
    answer = {
        "properties": {"height limit": [{"document_id": ENTITY, "quote": "75 feet"}]},
        "withheld_count": 1,
        "complete": True,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["query"] = parse_qs(request.url.query.decode())
        return httpx.Response(200, json=answer)

    with _client(handler) as client:
        result = client.ontology(PROJECT).get_entity_document_citations(ENTITY)

    assert result == answer
    assert seen["path"] == f"/api/ontology/entities/{ENTITY}/document-citations"
    assert seen["query"] == {"project_id": [PROJECT]}


def test_get_entity_document_citations_refuses_an_id_that_is_not_a_uuid() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - never sent
        raise AssertionError("no request expected")

    with _client(handler) as client:
        with pytest.raises(OntologyRequestError):
            client.ontology(PROJECT).get_entity_document_citations("not-an-id")
