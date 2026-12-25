"""Read-only ERP feeds: complete paging, revisions, credentials, and cancellation."""

import base64
import json
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from backend.core.connectors.runtime import SyncCancelledError
from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources import manufacturing_api as shared
from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.epicor import EpicorSource
from backend.core.connectors.sources.manufacturing_api import ManufacturingApiError
from backend.core.connectors.sources.paperless_parts import API_URL, PaperlessPartsSource

BAQ = "https://erp.example.com/Kinetic/api/v2/odata/ACME/BaqSvc/Production/Data"


def epicor(**config):
    return EpicorSource(
        {"username": "fixture-user", "password": "fixture-password", "api_key": "fixture-key"},
        {"baq_url": BAQ, "primary_keys": ["Job", "Operation"], **config},
    )


def paperless(**config):
    return PaperlessPartsSource({"api_token": "fixture-token"}, config)


@pytest.fixture
def commits(monkeypatch):
    calls = []

    def commit(**kwargs):
        calls.append(kwargs)
        return {"id": "fixture-table", "rows": len(kwargs["rows"]), "mode": "upsert"}

    monkeypatch.setattr(shared, "commit_tabular_table", commit)
    return calls


async def sync(source):
    source.bind_runtime(session_factory=Mock(), connector=SimpleNamespace(id="fixture-connector"))
    return [
        record.data["source_record"]
        for stream in source.streams()
        async for record in stream.read_records(SyncMode.INCREMENTAL, {"old_cursor": 100})
    ]


@pytest.mark.asyncio
async def test_epicor_reads_past_server_page_cap_and_preserves_nested_data(commits):
    source = epicor(page_size=500)
    nested = [{"text": "x" * 2000, "step": i} for i in range(30)]
    source.api.get = Mock(
        side_effect=[
            {"value": [{"Job": "J1", "Operation": 10, "Details": nested}]},
            {"value": [{"Job": "J1", "Operation": 20}]},
            {"value": []},
        ]
    )
    rows = await sync(source)
    assert len(rows) == 2
    assert json.loads(rows[0]["Details"]) == nested
    assert json.loads(rows[0]["_lodge_source_json"])["Details"] == nested
    assert [
        parse_qs(urlsplit(c.args[0]).query)["$skip"] for c in source.api.get.call_args_list
    ] == [
        ["0"],
        ["1"],
        ["2"],
    ]
    assert commits[0]["key_columns"] == ["Job", "Operation"]
    assert commits[0]["source_path"] == BAQ


@pytest.mark.asyncio
async def test_epicor_follows_continuation_and_rejects_cycles(commits):
    source = epicor()
    source.api.get = Mock(
        side_effect=[
            {"value": [{"Job": "J", "Operation": 1}], "@odata.nextLink": "?page=2"},
            {"value": [{"Job": "J", "Operation": 2}], "@odata.nextLink": "?page=2"},
        ]
    )
    with pytest.raises(ManufacturingApiError, match="pagination URL"):
        await sync(source)
    assert source.api.get.call_args_list[1].args[0] == BAQ + "?page=2"
    assert not commits


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"value": {}},
        {"value": [{"Job": "J"}]},
        {"value": [{"Job": "J", "Operation": 1}, {"Job": "J", "Operation": 1}]},
    ],
)
async def test_epicor_refuses_malformed_or_unkeyed_pages(payload, commits):
    source = epicor()
    source.api.get = Mock(return_value=payload)
    with pytest.raises(ManufacturingApiError):
        await sync(source)
    assert not commits


@pytest.mark.asyncio
async def test_repeated_server_page_fails_instead_of_truncating(commits):
    source = epicor()
    source.api.get = Mock(return_value={"value": [{"Job": "J", "Operation": 1}]})
    with pytest.raises(ManufacturingApiError, match="repeated a primary key"):
        await sync(source)


@pytest.mark.asyncio
async def test_paperless_preserves_quote_revisions_and_refreshes_old_details(commits):
    source = paperless()
    source.api.get = Mock(
        side_effect=[
            [7],
            {"number": 7, "order_items": [{"part": "P", "quantity": 4}]},
            [{"quote": 12, "revision_number": None}, {"quote": 12, "revision_number": 2}],
            {"number": 12, "revision_number": None, "id": 3},
            {"number": 12, "revision_number": 2, "id": 3},
        ]
    )
    rows = await sync(source)
    assert rows[1]["_lodge_quote_key"] != rows[2]["_lodge_quote_key"]
    assert json.loads(rows[0]["order_items"])[0]["quantity"] == 4
    assert source.api.get.call_args_list[0].args[0] == API_URL + "/orders/public/new"
    assert source.api.get.call_args_list[-1].args[0].endswith("/quotes/public/12?revision=2")
    assert commits[0]["key_columns"] == ["number"]
    assert commits[1]["key_columns"] == ["_lodge_quote_key"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "index, detail",
    [
        ({"results": [1]}, {}),
        (["../secrets"], {}),
        ([True], {}),
        ([1], {"number": 2}),
        ([1, 1], {"number": 1}),
    ],
)
async def test_paperless_rejects_bad_indexes_and_mismatched_details(index, detail, commits):
    source = paperless(streams=["orders"])
    source.api.get = Mock(side_effect=[index, detail])
    with pytest.raises(ManufacturingApiError):
        await sync(source)
    assert not commits


@pytest.mark.asyncio
async def test_cancel_stops_between_paperless_detail_requests(commits):
    source = paperless(streams=["orders"])
    cancelled = False

    def get(url):
        nonlocal cancelled
        if url.endswith("/new"):
            return [1, 2]
        cancelled = True
        return {"number": 1}

    source.api.get = Mock(side_effect=get)
    source.set_cancel_checker(lambda: cancelled)
    with pytest.raises(SyncCancelledError):
        await sync(source)
    assert source.api.get.call_count == 2
    assert not commits


@pytest.mark.asyncio
async def test_table_commits_are_bounded_and_failures_propagate(commits):
    source = epicor()
    source.api.get = Mock(
        side_effect=[
            {"value": [{"Job": "J", "Operation": i} for i in range(1001)]},
            {"value": []},
        ]
    )
    assert len(await sync(source)) == 1001
    assert [len(c["rows"]) for c in commits] == [500, 500, 1]
    assert (
        source.finalize_sync(session_factory=None, connector=None, processed_document_ids=[])[
            "epicor"
        ]["tables"][0]["rows"]
        == 1001
    )


@pytest.mark.asyncio
async def test_preview_is_bounded_and_does_not_write(commits):
    source = epicor()
    source.api.get = Mock(return_value={"value": [{"Job": "J", "Operation": i} for i in range(10)]})
    preview = await source.preview_sync(
        session_factory=None, connector=None, streams=source.streams()
    )
    assert len(preview["records"]) == 5
    assert "Preview" in preview["warnings"][0]
    assert not commits


@pytest.mark.parametrize(
    "url",
    [
        "http://erp.example.com/api",
        "https://user:pass@erp.example.com/api",
        BAQ + "?api-key=fixture",
        BAQ + "#fragment",
        "https://erp.example.com/not-a-baq",
    ],
)
def test_epicor_rejects_unsafe_configuration(url):
    with pytest.raises(ValueError):
        epicor(baq_url=url)


@pytest.mark.parametrize(
    "url",
    [
        "https://other.example.com/data",
        BAQ.replace("ACME", "OTHER"),
        BAQ.replace("https:", "http:"),
        BAQ.replace("erp.example.com", "erp.example.com:444"),
        "https://user@erp.example.com/Kinetic/api/v2/odata/ACME/BaqSvc/Production/Data",
    ],
)
def test_credentials_are_scoped_to_exact_epicor_endpoint(monkeypatch, url):
    monkeypatch.setattr(shared, "is_public_http_url", lambda _: True)
    assert not epicor().api.authorizes(url)


def test_transport_enforces_egress_at_callsite_and_never_follows_redirects(monkeypatch):
    source = epicor()
    seen = []
    monkeypatch.setattr(shared, "is_public_http_url", lambda _: False)

    def guarded_fetch(url, **kwargs):
        seen.append(kwargs)
        assert not kwargs["authorizer"](url)
        raise shared.EgressError("upstream-secret-must-not-leak")

    monkeypatch.setattr(shared, "fetch", guarded_fetch)
    with pytest.raises(ManufacturingApiError, match="blocked") as exc:
        source.api.get(BAQ)
    assert "upstream-secret" not in str(exc.value)
    assert seen[0]["method"] == "GET"
    assert seen[0]["max_redirects"] == 0


def test_authentication_headers_and_fixed_paperless_host():
    api = epicor().api
    assert api.headers["X-API-Key"] == "fixture-key"
    assert (
        base64.b64decode(api.headers["Authorization"].split()[1])
        == b"fixture-user:fixture-password"
    )
    source = EpicorSource(
        {"api_key": "fixture-key", "bearer_token": "fixture-token"},
        {
            "baq_url": BAQ,
            "primary_keys": ["Key"],
            "authentication": "bearer",
        },
    )
    assert source.api.headers["Authorization"] == "Bearer fixture-token"
    assert paperless().api.headers["Authorization"] == "API-Token fixture-token"
    assert paperless().api.endpoint == API_URL


@pytest.mark.parametrize(
    "status, kind",
    [
        (401, "auth_revoked"),
        (403, "permission_drift"),
        (429, "rate_limited"),
        (503, "upstream_5xx"),
    ],
)
def test_http_errors_preserve_retry_after_without_exposing_body(monkeypatch, status, kind):
    monkeypatch.setattr(
        shared,
        "fetch",
        lambda *a, **k: SimpleNamespace(
            status=status,
            headers={"Retry-After": "120"},
            body=b"secret-body",
            truncated=False,
        ),
    )
    with pytest.raises(ManufacturingApiError) as exc:
        epicor().api.get(BAQ)
    classified = EpicorSource.categorize_error(exc.value)
    assert classified.kind == kind
    assert classified.retry_after == 120
    assert "secret-body" not in classified.message


@pytest.mark.parametrize("body, truncated", [(b'{"value":[]}', True), (b"not-json", False)])
def test_invalid_or_oversize_response_cannot_appear_successful(monkeypatch, body, truncated):
    monkeypatch.setattr(
        shared,
        "fetch",
        lambda *a, **k: SimpleNamespace(
            status=200,
            headers={},
            body=body,
            truncated=truncated,
        ),
    )
    with pytest.raises(ManufacturingApiError):
        epicor().api.get(BAQ)


def test_registry_manifests_are_renderable_and_secrets_are_masked():
    from backend.tests.contracts.connectors.test_connector_manifest_contract import (
        _validate_top_level_schema,
    )

    for name in ("epicor", "paperless_parts"):
        spec = SourceRegistry.get(name).spec()
        _validate_top_level_schema(name, spec.config_schema)
        _validate_top_level_schema(name, spec.credentials_schema)
        assert spec.features["supports_incremental"] is False
        for field, schema in spec.credentials_schema["properties"].items():
            if field != "username":
                assert schema["x-lodge-secret"] is True


@pytest.mark.asyncio
async def test_large_records_flush_by_bytes_and_domain_status_is_not_worker_status(commits):
    source = paperless(streams=["orders"])
    source.api.get = Mock(
        side_effect=[
            [1, 2],
            {"number": 1, "status": "error", "notes": "x" * (4 * 1024 * 1024)},
            {"number": 2, "status": "skipped"},
        ]
    )
    source.bind_runtime(session_factory=Mock(), connector=SimpleNamespace(id="fixture"))
    records = [r async for r in source.streams()[0].read_records(SyncMode.FULL_REFRESH)]
    assert all("status" not in record.data for record in records)
    assert records[0].data["source_record"]["status"] == "error"
    assert [len(call["rows"]) for call in commits] == [1, 1]


@pytest.mark.asyncio
async def test_duplicate_epicor_key_on_later_different_page_is_rejected(commits):
    source = epicor()
    source.api.get = Mock(
        side_effect=[
            {"value": [{"Job": "J", "Operation": 1}]},
            {"value": [{"Job": "J", "Operation": 2}, {"Job": "J", "Operation": 1}]},
        ]
    )
    with pytest.raises(ManufacturingApiError, match="primary key"):
        await sync(source)
    assert not commits


@pytest.mark.asyncio
async def test_table_write_failure_is_not_reported_as_a_success(monkeypatch):
    source = paperless(streams=["orders"])
    source.api.get = Mock(side_effect=[[1], {"number": 1}])
    monkeypatch.setattr(
        shared, "commit_tabular_table", Mock(side_effect=RuntimeError("write failed"))
    )
    with pytest.raises(RuntimeError, match="write failed"):
        await sync(source)
    assert source.finalize_sync(
        session_factory=None,
        connector=None,
        processed_document_ids=[],
    ) == {"paperless_parts": {"tables": []}}


@pytest.mark.asyncio
async def test_reserved_field_collision_is_not_overwritten(commits):
    source = paperless(streams=["orders"])
    source.api.get = Mock(side_effect=[[1], {"number": 1, "_lodge_source_json": "upstream"}])
    with pytest.raises(ManufacturingApiError, match="collides"):
        await sync(source)
    assert not commits


@pytest.mark.asyncio
async def test_empty_source_is_successful_without_deleting_existing_records(commits):
    source = paperless(streams=["orders"])
    source.api.get = Mock(return_value=[])
    assert await sync(source) == []
    assert not commits
