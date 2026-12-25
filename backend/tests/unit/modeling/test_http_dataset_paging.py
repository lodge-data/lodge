"""Pagination and parameter sweeps for the generic HTTP dataset connector.

The failure this guards against is not a crash: it is a sync that reads page 1
of 40, reports success, and produces a table indistinguishable from a complete
one. Every test here is about the connector reaching all of the data, or
failing loudly when it cannot.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

import backend.core.connectors.sources.http_dataset.source as http_dataset_source
from backend.core.connectors.sources.http_dataset.paging import (
    PagingConfigError,
    RequestPlan,
    build_request,
    parse_pagination,
    parse_sweeps,
)
from backend.core.connectors.sources.http_dataset.records import HttpDatasetDataError
from backend.core.connectors.sources.http_dataset.source import (
    HttpDatasetConfigError,
    HttpDatasetSource,
)

pytestmark = pytest.mark.unit


BASE_CONFIG: dict[str, Any] = {
    "dataset_url": "https://example.com/api/search",
    "data_format": "json",
    "records_path": "results",
    "output_table_name": "Awards",
    "primary_key": ["id"],
    "http_method": "POST",
    "request_body": '{"filters": {"agency": "DoD"}}',
}


def _source(monkeypatch: pytest.MonkeyPatch, **overrides: Any) -> HttpDatasetSource:
    monkeypatch.setattr(http_dataset_source, "_public_url", lambda value: value)
    return HttpDatasetSource({}, {**BASE_CONFIG, **overrides})


async def _drain(source: HttpDatasetSource, handler: Any) -> list[dict[str, Any]]:
    """Run the stream against a stubbed transport and return every row."""
    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    def _client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(http_dataset_source.httpx, "AsyncClient", _client)
        stream = source.streams()[0]
        return [record.data async for record in stream.read_records("full_refresh")]


def _page_response(request: httpx.Request, *, rows: list[dict], has_next: bool) -> httpx.Response:
    return httpx.Response(
        200,
        json={"results": rows, "page_metadata": {"hasNext": has_next}},
        headers={"content-type": "application/json"},
    )


class TestPaginationWalk:
    @pytest.mark.anyio
    async def test_follows_pages_until_the_api_says_stop(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(
            monkeypatch,
            pagination=json.dumps(
                {
                    "mode": "page_number",
                    "param": "page",
                    "location": "body_json",
                    "page_size_param": "limit",
                    "page_size": 2,
                    "has_more_path": "page_metadata.hasNext",
                    "max_pages": 10,
                }
            ),
        )
        seen_pages: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            page = body["page"]
            seen_pages.append(page)
            # Page size and the untouched base filter both ride along.
            assert body["limit"] == 2
            assert body["filters"]["agency"] == "DoD"
            rows = [{"id": f"{page}-a"}, {"id": f"{page}-b"}]
            return _page_response(request, rows=rows, has_next=page < 3)

        rows = await _drain(source, handler)

        assert seen_pages == [1, 2, 3]
        assert [row["id"] for row in rows] == [
            "1-a", "1-b", "2-a", "2-b", "3-a", "3-b",
        ]

    @pytest.mark.anyio
    async def test_empty_page_ends_a_walk_with_no_metadata(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Many APIs publish neither a cursor nor a has-more flag; an empty
        page is the only end-of-results signal they give."""
        source = _source(
            monkeypatch,
            pagination=json.dumps(
                {"mode": "page_number", "param": "page", "location": "body_json", "max_pages": 10}
            ),
        )

        def handler(request: httpx.Request) -> httpx.Response:
            page = json.loads(request.content)["page"]
            rows = [{"id": str(page)}] if page <= 2 else []
            return httpx.Response(200, json={"results": rows})

        rows = await _drain(source, handler)

        assert [row["id"] for row in rows] == ["1", "2"]

    @pytest.mark.anyio
    async def test_hitting_max_pages_with_more_data_fails_the_sync(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The whole point. A short table that looks complete is worse than a
        failed sync, so the cap raises rather than truncating."""
        source = _source(
            monkeypatch,
            pagination=json.dumps(
                {
                    "mode": "page_number",
                    "param": "page",
                    "location": "body_json",
                    "has_more_path": "page_metadata.hasNext",
                    "max_pages": 2,
                }
            ),
        )

        def handler(request: httpx.Request) -> httpx.Response:
            page = json.loads(request.content)["page"]
            return _page_response(request, rows=[{"id": str(page)}], has_next=True)

        with pytest.raises(HttpDatasetDataError, match="max_pages=2"):
            await _drain(source, handler)

    @pytest.mark.anyio
    async def test_max_pages_matching_the_data_exactly_is_not_an_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(
            monkeypatch,
            pagination=json.dumps(
                {
                    "mode": "page_number",
                    "param": "page",
                    "location": "body_json",
                    "has_more_path": "page_metadata.hasNext",
                    "max_pages": 2,
                }
            ),
        )

        def handler(request: httpx.Request) -> httpx.Response:
            page = json.loads(request.content)["page"]
            return _page_response(request, rows=[{"id": str(page)}], has_next=page < 2)

        rows = await _drain(source, handler)
        assert [row["id"] for row in rows] == ["1", "2"]

    @pytest.mark.anyio
    async def test_cursor_mode_follows_the_response_cursor(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(
            monkeypatch,
            pagination=json.dumps(
                {
                    "mode": "cursor",
                    "param": "cursor",
                    "location": "body_json",
                    "next_cursor_path": "meta.next",
                    "max_pages": 10,
                }
            ),
        )
        cursors: list[Any] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            cursors.append(body.get("cursor"))
            step = len(cursors)
            return httpx.Response(
                200,
                json={
                    "results": [{"id": str(step)}],
                    "meta": {"next": f"c{step}" if step < 3 else None},
                },
            )

        rows = await _drain(source, handler)

        # The opening request carries no cursor at all: sending an empty one is
        # how an API rejects the first call of every sync.
        assert cursors == [None, "c1", "c2"]
        assert [row["id"] for row in rows] == ["1", "2", "3"]

    @pytest.mark.anyio
    async def test_offset_mode_advances_by_page_size(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(
            monkeypatch,
            http_method="GET",
            request_body=None,
            pagination=json.dumps(
                {
                    "mode": "offset",
                    "param": "offset",
                    "location": "query",
                    "page_size": 50,
                    "start": 0,
                    "max_pages": 10,
                }
            ),
        )
        offsets: list[str | None] = []

        def handler(request: httpx.Request) -> httpx.Response:
            offset = request.url.params.get("offset")
            offsets.append(offset)
            rows = [{"id": offset}] if int(offset) < 100 else []
            return httpx.Response(200, json={"results": rows})

        rows = await _drain(source, handler)

        assert offsets == ["0", "50", "100"]
        assert [row["id"] for row in rows] == ["0", "50"]


class TestParameterSweep:
    @pytest.mark.anyio
    async def test_runs_the_walk_once_per_combination(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(
            monkeypatch,
            parameter_sweep=json.dumps(
                [
                    {
                        "param": "filters.year",
                        "location": "body_json",
                        "label": "year",
                        "values": [2021, 2022],
                    },
                    {
                        "param": "filters.keyword",
                        "location": "body_json",
                        "label": "keyword",
                        "values": ["artillery", "energetics"],
                    },
                ]
            ),
            pagination=json.dumps(
                {
                    "mode": "page_number",
                    "param": "page",
                    "location": "body_json",
                    "has_more_path": "page_metadata.hasNext",
                    "max_pages": 5,
                }
            ),
        )
        combos: list[tuple[Any, Any, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            filters = body["filters"]
            combos.append((filters["year"], filters["keyword"], body["page"]))
            return _page_response(
                request,
                rows=[{"id": f"{filters['year']}-{filters['keyword']}"}],
                has_next=False,
            )

        rows = await _drain(source, handler)

        assert combos == [
            (2021, "artillery", 1),
            (2021, "energetics", 1),
            (2022, "artillery", 1),
            (2022, "energetics", 1),
        ]
        # Labels make rows from different queries distinguishable once merged.
        assert {(row["year"], row["keyword"]) for row in rows} == {
            (2021, "artillery"),
            (2021, "energetics"),
            (2022, "artillery"),
            (2022, "energetics"),
        }

    @pytest.mark.anyio
    async def test_label_never_overwrites_a_column_the_payload_carries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The source's own value wins: a sweep label is provenance about the
        request, not an authority over the data."""
        source = _source(
            monkeypatch,
            parameter_sweep=json.dumps(
                [
                    {
                        "param": "filters.year",
                        "location": "body_json",
                        "label": "year",
                        "values": [2021],
                    }
                ]
            ),
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"results": [{"id": "a", "year": 1999}]})

        rows = await _drain(source, handler)
        assert rows[0]["year"] == 1999

    @pytest.mark.anyio
    async def test_query_sweep_replaces_a_param_already_in_the_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = _source(
            monkeypatch,
            dataset_url="https://example.com/api/search?year=1900",
            http_method="GET",
            request_body=None,
            parameter_sweep=json.dumps(
                [{"param": "year", "location": "query", "values": [2021, 2022]}]
            ),
        )
        years: list[list[str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            # One value, not two: the pinned 1900 is replaced, not appended.
            years.append(request.url.params.get_list("year"))
            return httpx.Response(200, json={"results": [{"id": "a"}]})

        await _drain(source, handler)
        assert years == [["2021"], ["2022"]]


class TestConfigValidation:
    def test_rejects_body_param_without_a_json_body(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(HttpDatasetConfigError, match="request_body to be a JSON object"):
            _source(
                monkeypatch,
                http_method="GET",
                request_body=None,
                pagination=json.dumps(
                    {"mode": "page_number", "param": "page", "location": "body_json"}
                ),
            )

    def test_rejects_envelope_paging_on_a_non_json_format(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A CSV response has no envelope to read hasNext out of, so honouring
        the setting would mean silently ignoring it."""
        with pytest.raises(HttpDatasetConfigError, match="requires a JSON data_format"):
            _source(
                monkeypatch,
                data_format="csv",
                records_path=None,
                pagination=json.dumps(
                    {
                        "mode": "page_number",
                        "param": "page",
                        "location": "body_json",
                        "has_more_path": "meta.more",
                    }
                ),
            )

    def test_rejects_multi_request_on_the_browser_profile(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with pytest.raises(HttpDatasetConfigError, match="request_profile"):
            _source(
                monkeypatch,
                request_profile="browser_compatible",
                pagination=json.dumps(
                    {"mode": "page_number", "param": "page", "location": "query"}
                ),
            )

    def test_offset_mode_requires_a_page_size(self) -> None:
        with pytest.raises(PagingConfigError, match="page_size is required"):
            parse_pagination({"mode": "offset", "param": "offset"})

    def test_cursor_mode_requires_a_cursor_path(self) -> None:
        with pytest.raises(PagingConfigError, match="next_cursor_path is required"):
            parse_pagination({"mode": "cursor", "param": "cursor"})

    def test_rejects_an_unknown_mode(self) -> None:
        with pytest.raises(PagingConfigError, match="pagination.mode must be one of"):
            parse_pagination({"mode": "keyset", "param": "after"})

    def test_rejects_a_duplicate_sweep_axis(self) -> None:
        with pytest.raises(PagingConfigError, match="twice for the same location"):
            parse_sweeps(
                [
                    {"param": "year", "location": "query", "values": [1]},
                    {"param": "year", "location": "query", "values": [2]},
                ]
            )

    def test_rejects_an_empty_value_list(self) -> None:
        with pytest.raises(PagingConfigError, match="non-empty array"):
            parse_sweeps([{"param": "year", "location": "query", "values": []}])

    def test_combination_explosion_fails_at_config_time(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A typo that produces 40,000 requests should fail before the first
        one, not four hours in."""
        with pytest.raises(HttpDatasetConfigError, match="combinations"):
            _source(
                monkeypatch,
                parameter_sweep=json.dumps(
                    [
                        {"param": "a", "location": "query", "values": list(range(200))},
                        {"param": "b", "location": "query", "values": list(range(200))},
                    ]
                ),
            )


class TestRequestBuilding:
    def test_base_body_is_never_mutated_across_requests(self) -> None:
        """Each request deep-copies the body. Sharing it would leak one page's
        parameters into the next, which reads as an API bug for days."""
        plan = RequestPlan(
            pagination=parse_pagination(
                {"mode": "page_number", "param": "page", "location": "body_json"}
            ),
            sweeps=parse_sweeps(
                [{"param": "filters.year", "location": "body_json", "values": [2021, 2022]}]
            ),
        )
        base = {"filters": {"agency": "DoD"}}

        first = build_request(plan, base_body=base, combination=(2021,), page_index=0, cursor=None)
        second = build_request(plan, base_body=base, combination=(2022,), page_index=1, cursor=None)

        assert base == {"filters": {"agency": "DoD"}}
        assert first.body["filters"] == {"agency": "DoD", "year": 2021}
        assert second.body["filters"] == {"agency": "DoD", "year": 2022}
        assert first.body["page"] == 1
        assert second.body["page"] == 2

    def test_no_pagination_and_no_sweep_is_one_plain_request(self) -> None:
        plan = RequestPlan()
        assert plan.is_multi_request is False
        assert plan.sweep_combinations() == [()]
        request = build_request(plan, base_body={"a": 1}, combination=(), page_index=0, cursor=None)
        assert request.query_params == {}
        assert request.body == {"a": 1}
