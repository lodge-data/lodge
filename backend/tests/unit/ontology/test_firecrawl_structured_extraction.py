"""Schema-driven Firecrawl extraction contracts and records."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.core.connectors.sources.firecrawl.structured_extraction import (
    parse_extraction_contract,
)
from backend.tests.unit.pipelines.firecrawl_connector_helpers import *  # noqa: F403


def test_extract_requires_a_records_array_contract() -> None:
    with pytest.raises(FirecrawlConfigError, match="must describe an array"):
        parse_extraction_contract(
            {
                "type": "object",
                "properties": {"records": {"type": "string"}},
            }
        )


def test_extract_rejects_nested_table_cells() -> None:
    schema = _extract_schema()
    schema["properties"]["records"]["items"]["properties"]["raw"] = {"type": "object"}

    with pytest.raises(FirecrawlConfigError, match="must be a scalar"):
        parse_extraction_contract(schema)


def test_extract_rejects_schema_references() -> None:
    schema = _extract_schema()
    schema["properties"]["records"]["items"]["properties"]["name"] = {
        "$ref": "https://example.com/name-schema.json"
    }

    with pytest.raises(FirecrawlConfigError, match="must be self-contained"):
        parse_extraction_contract(schema)


def test_extract_key_columns_must_exist() -> None:
    with pytest.raises(FirecrawlConfigError, match="unknown column"):
        FirecrawlSource(
            credentials=_creds(),
            config=_extract_config(extraction_key_columns=["missing"]),
        )


@pytest.mark.asyncio
async def test_extract_materializes_one_validated_row_per_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema = _extract_schema()
    schema["properties"]["records"]["items"]["additionalProperties"] = True
    source = FirecrawlSource(
        credentials=_creds(),
        config=_extract_config(
            extraction_schema=json.dumps(schema),
            extraction_prompt="Extract every athlete exactly once.",
            extraction_key_columns=["name", "season"],
        ),
    )
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "json": {
                        "records": [
                            {
                                "name": "Ada Rower",
                                "season": "2024-25",
                                "height_inches": 70,
                                "uncontracted": "must not become a DataTable column",
                            },
                            {
                                "name": "Grace Coxswain",
                                "season": "2024-25",
                                "height_inches": None,
                            },
                        ]
                    }
                },
            },
        )

    _patch_async_client(monkeypatch, handler)
    rows = [
        record.data
        async for record in source.streams()[0].read_records(
            sync_mode=None,
            stream_state=None,
        )
    ]

    assert captured["path"] == "/v2/scrape"
    json_format = captured["body"]["formats"][0]
    assert json_format["type"] == "json"
    assert json_format["schema"] == schema
    assert json_format["prompt"] == "Extract every athlete exactly once."
    assert source._key_columns == ["name", "season"]
    assert [row["name"] for row in rows] == ["Ada Rower", "Grace Coxswain"]
    assert rows[0]["lodge_source_url"] == "https://example.com/roster"
    assert rows[0]["lodge_record_index"] == 0
    assert rows[0]["lodge_extraction_status"] == "ok"
    assert rows[0]["lodge_extraction_error"] is None
    assert "uncontracted" not in rows[0]


@pytest.mark.asyncio
async def test_extract_refuses_provider_output_that_breaks_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = FirecrawlSource(credentials=_creds(), config=_extract_config())

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"json": {"records": [{"name": "Missing season", "height_inches": 70}]}},
            },
        )

    _patch_async_client(monkeypatch, handler)

    with pytest.raises(FirecrawlConfigError, match="violated the extraction schema"):
        _ = [
            record
            async for record in source.streams()[0].read_records(
                sync_mode=None,
                stream_state=None,
            )
        ]


@pytest.mark.asyncio
async def test_extract_http_failure_is_a_provenance_backed_error_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = FirecrawlSource(credentials=_creds(), config=_extract_config())

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="temporarily unavailable")

    _patch_async_client(monkeypatch, handler)

    with pytest.raises(FirecrawlConfigError, match="error for every requested item"):
        _ = [
            record
            async for record in source.streams()[0].read_records(
                sync_mode=None,
                stream_state=None,
            )
        ]
