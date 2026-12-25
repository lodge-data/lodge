"""Summary reads retry a retryable refusal on their own and raise typed errors."""

from __future__ import annotations

import json

import httpx
import pytest
from lodge_sdk import ApiError, LodgeClient, SummaryRetryPolicy
from lodge_sdk.http_resilience import RetryPolicy

PROJECT = "00000000-0000-4000-8000-000000000001"
SUMMARY = {
    "entity_type": "person",
    "property_names": ["gp"],
    "history_summary": {
        "start": "2020-01-01T00:00:00Z",
        "end": "2022-01-01T00:00:00Z",
        "anchor_property": "gp",
        "projection": {"measures": ["entity_count"]},
    },
}
OK = {
    "as_of": "2022-01-01T00:00:00Z",
    "items": [],
    "summaries_complete": True,
    "summary_index": {"measures": {"entity_count": 2}, "windows": [], "available_windows": []},
}
WARMING = {
    "detail": {
        "code": "summary_projection_warming",
        "message": "Summary projection is warming.",
        "retry_after_seconds": 5,
    }
}


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def policy(self, **overrides) -> SummaryRetryPolicy:
        return SummaryRetryPolicy(sleep=self.sleep, now=lambda: self.now, **overrides)


def _client(handler, **options) -> LodgeClient:
    return LodgeClient(
        base_url="https://lodge.test",
        api_key="exk",
        transport=httpx.MockTransport(handler),
        **options,
    )


def _warming_response(headers=None) -> httpx.Response:
    return httpx.Response(503, json=WARMING, headers=headers or {"Retry-After": "5"})


def test_api_error_exposes_status_code_and_retry_hint() -> None:
    error = ApiError(503, "x", WARMING, "5")
    assert (error.status, error.code, error.retry_after) == (503, "summary_projection_warming", 5.0)
    assert ApiError(503, "x", WARMING).retry_after == 5.0
    assert ApiError(404, "x", {"detail": "missing"}).code is None
    assert ApiError(404, "x", None).retry_after is None
    assert ApiError(503, "x", None, "soon").retry_after is None


def test_client_raises_the_typed_error_with_the_retry_after_header() -> None:
    with _client(lambda request: _warming_response({"Retry-After": "7"})) as client:
        with pytest.raises(ApiError) as raised:
            client.get("/api/anything")
    assert raised.value.status == 503
    assert raised.value.code == "summary_projection_warming"
    assert raised.value.retry_after == 7.0


def test_a_warming_projection_is_retried_honoring_the_servers_hint() -> None:
    calls: list[str] = []
    clock = Clock()

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        assert json.loads(request.content)["cohort"]["entity_type"] == "person"
        return _warming_response() if len(calls) < 3 else httpx.Response(200, json=OK)

    with _client(handler) as client:
        reads = client.ontology(PROJECT, summary_retry=clock.policy())
        result = reads.query_entities_time_series_summary(**SUMMARY)

    assert calls == ["/api/ontology/entities/timeseries-snapshot/batch"] * 3
    assert clock.sleeps == [5.0, 5.0]
    assert result["summary_index"]["measures"] == {"entity_count": 2}


def test_batch_summary_reads_retry_too_but_plain_snapshots_do_not() -> None:
    clock = Clock()
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _warming_response() if calls["n"] == 1 else httpx.Response(200, json=OK)

    # The client's own Retry-After policy is off so only the summary layer acts.
    with _client(handler, retry=RetryPolicy(max_retries=0)) as client:
        reads = client.ontology(PROJECT, summary_retry=clock.policy())
        reads.get_entities_time_series_snapshot(
            ["00000000-0000-4000-8000-000000000002"],
            as_of="2022-01-01T00:00:00Z",
            include_snapshot=False,
            history_summary=SUMMARY["history_summary"],
        )
        assert calls["n"] == 2

        calls["n"] = 0
        with pytest.raises(ApiError):
            reads.get_entities_time_series_snapshot(
                ["00000000-0000-4000-8000-000000000002"], as_of="2022-01-01T00:00:00Z"
            )
        assert calls["n"] == 1


def test_without_a_hint_the_backoff_doubles_up_to_its_ceiling() -> None:
    clock = Clock()
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 6:
            return httpx.Response(503, json={"detail": "busy"})
        return httpx.Response(200, json=OK)

    with _client(handler) as client:
        reads = client.ontology(PROJECT, summary_retry=clock.policy())
        reads.query_entities_time_series_summary(**SUMMARY)
    assert clock.sleeps == [1.0, 2.0, 4.0, 8.0, 10.0]


def test_a_non_retryable_refusal_is_raised_immediately() -> None:
    clock = Clock()
    with _client(lambda request: httpx.Response(403, json={"detail": "no"})) as client:
        reads = client.ontology(PROJECT, summary_retry=clock.policy())
        with pytest.raises(ApiError) as raised:
            reads.query_entities_time_series_summary(**SUMMARY)
    assert raised.value.status == 403
    assert clock.sleeps == []


def test_an_unavailable_projection_is_not_retried() -> None:
    clock = Clock()
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            503,
            json={"detail": {"code": "summary_projection_unavailable", "message": "unavailable"}},
        )

    with _client(handler) as client:
        reads = client.ontology(PROJECT, summary_retry=clock.policy())
        with pytest.raises(ApiError) as raised:
            reads.query_entities_time_series_summary(**SUMMARY)
    assert raised.value.code == "summary_projection_unavailable"
    assert calls == 1
    assert clock.sleeps == []


def test_the_original_error_is_raised_once_the_retry_budget_is_spent() -> None:
    clock = Clock()
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return _warming_response()

    with _client(handler) as client:
        reads = client.ontology(PROJECT, summary_retry=clock.policy(budget_seconds=12.0))
        with pytest.raises(ApiError) as raised:
            reads.query_entities_time_series_summary(**SUMMARY)
    assert raised.value.code == "summary_projection_warming"
    assert calls["n"] == 3
