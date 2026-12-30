"""Unit tests for the Firecrawl agent tools.

These test the tool-layer behavior the tools add -- result shaping, markdown
truncation, graceful handling when Firecrawl is unreachable, the enable gate,
and input validation -- by stubbing the connector request functions
(``search_one``/``map_one``/``scrape_one``), whose own HTTP/retry/row logic is
covered by the connector's tests.
"""

from __future__ import annotations

import json

import httpx
import pytest

import backend.core.agent.firecrawl_extract_tool as extract_fc
import backend.core.agent.firecrawl_tool as fc
from backend.core.agent.firecrawl_tool import (
    FirecrawlExtractTool,
    FirecrawlMapTool,
    FirecrawlScrapeTool,
    firecrawl_agent_tools_enabled,
)
from backend.core.agent.loop.messages import (
    LOSSLESS_EXTRACTION_HISTORY_CHARS,
    build_tool_history_content,
    split_tool_result_payload,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _crawler_configured(monkeypatch) -> None:
    monkeypatch.setenv("LODGE_FIRECRAWL_ENABLED", "true")


async def test_map_shapes_urls_and_passes_search(monkeypatch) -> None:
    captured: dict = {}

    async def fake_map(source, client, url):
        captured["map_search"] = source._map_search
        captured["map_limit"] = source._map_limit
        # map_one returns the discovered URL under ``found_url`` (not ``url``).
        return [
            {"status": "ok", "found_url": "https://p.org/staff"},
            {"status": "error", "found_url": "firecrawl-map-error:x"},  # dropped
            {"status": "ok", "found_url": "https://p.org/contact"},
        ]

    monkeypatch.setattr(fc, "map_one", fake_map)
    result = await FirecrawlMapTool().execute({"url": "https://p.org", "search": "staff"})
    assert captured["map_search"] == "staff"
    # Firecrawl's map limit is capped to what we actually return.
    assert captured["map_limit"] == fc._MAX_MAP_URLS
    assert result["status"] == "ok"
    assert result["urls"] == ["https://p.org/staff", "https://p.org/contact"]


def _direct_fetch(monkeypatch, outcome) -> list[tuple[str, dict]]:
    calls: list[tuple[str, dict]] = []

    async def fake_fetch(url, **kwargs):
        calls.append((url, kwargs))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(fc, "is_public_http_url", lambda _url: True)
    monkeypatch.setattr(fc, "fetch_public_url", fake_fetch)
    return calls


def _crawler(monkeypatch, outcome) -> list[str]:
    calls: list[str] = []

    async def fake_scrape(source, client, url):
        calls.append(url)
        if isinstance(outcome, Exception):
            raise outcome
        return {"url": url, **outcome}

    monkeypatch.setattr(fc, "scrape_one", fake_scrape)
    return calls


_PAGE = (
    b"<html><head><title>Plant expansion</title></head><body><main>"
    b"<h1>Plant expansion</h1><p>The company adds a second weld line.</p>"
    b"</main></body></html>"
)


async def test_scrape_reads_plain_pages_directly_without_the_crawler(monkeypatch) -> None:
    calls = _direct_fetch(monkeypatch, (_PAGE, "text/html"))
    crawled = _crawler(monkeypatch, AssertionError("crawler must not run"))

    result = await FirecrawlScrapeTool().execute({"url": "https://p.org/x"})

    assert result["status"] == "ok"
    assert result["retrieval_method"] == "direct_fetch"
    assert result["title"] == "Plant expansion"
    assert "second weld line" in result["markdown"]
    assert calls[0][0] == "https://p.org/x"
    assert "LodgeResearch" in calls[0][1]["headers"]["User-Agent"]
    assert crawled == []


async def test_scrape_returns_the_whole_page_with_links_and_pictures_in_place(monkeypatch) -> None:
    page = (
        b"<html><body><nav><a href='/tickets'>Tickets</a></nav>"
        b"<article>Final score</article><div><h2>Roster</h2><!-- hidden -->"
        b"<img src='/ada.jpg' alt='Ada'><a href='roster/ada/1'>Ada</a>"
        b"<span>Hometown</span> <span>Portland</span></div></body></html>"
    )
    _direct_fetch(monkeypatch, (page, "text/html"))

    result = await FirecrawlScrapeTool().execute({"url": "https://p.org/crew/2024"})

    assert result["markdown"].splitlines() == [
        "[Tickets](https://p.org/tickets)",
        "Final score",
        "## Roster",
        "![Ada](https://p.org/ada.jpg) [Ada](https://p.org/crew/roster/ada/1) Hometown Portland",
    ]


async def test_scrape_works_without_a_crawler_and_says_when_a_page_needs_one(monkeypatch) -> None:
    monkeypatch.setenv("LODGE_FIRECRAWL_ENABLED", "false")
    crawled = _crawler(monkeypatch, AssertionError("crawler must not run"))
    _direct_fetch(monkeypatch, (_PAGE, "text/html"))
    assert (await FirecrawlScrapeTool().execute({"url": "https://p.org/x"}))["status"] == "ok"

    _direct_fetch(monkeypatch, fc.EgressError("Host returned 403."))
    blocked = await FirecrawlScrapeTool().execute({"url": "https://p.org/x"})

    assert blocked["status"] == "error"
    assert "403" in blocked["error"]
    assert "no crawler is set up" in blocked["error"]

    shell = b'<html><body><div id="root">Loading</div><script src="a.js"></script></body></html>'
    _direct_fetch(monkeypatch, (shell, "text/html"))
    unrendered = await FirecrawlScrapeTool().execute({"url": "https://p.org/x"})
    assert unrendered["markdown"] == "Loading"
    assert "JavaScript" in unrendered["note"]
    assert crawled == []


async def test_scrape_sends_blocked_pages_to_the_crawler_with_complete_markdown(
    monkeypatch,
) -> None:
    long_md = "x" * 20_000
    _direct_fetch(monkeypatch, fc.EgressError("Host returned 403."))
    _crawler(monkeypatch, {"status": "ok", "title": "T", "markdown": long_md})

    result = await FirecrawlScrapeTool().execute({"url": "https://p.org/staff"})

    assert result["status"] == "ok"
    assert result["retrieval_method"] == "firecrawl"
    assert result["markdown"] == long_md
    assert result["direct_fetch_error"] == "Host returned 403."
    assert result["retrieved_at"]


async def test_scrape_sends_javascript_shells_to_the_crawler(monkeypatch) -> None:
    shell = b'<html><body><div id="root"></div><script src="a.js"></script></body></html>'
    _direct_fetch(monkeypatch, (shell, "text/html"))
    crawled = _crawler(monkeypatch, {"status": "ok", "title": "App", "markdown": "rendered"})

    result = await FirecrawlScrapeTool().execute({"url": "https://p.org/app"})

    assert result["retrieval_method"] == "firecrawl"
    assert result["markdown"] == "rendered"
    assert "JavaScript shell" in result["direct_fetch_error"]
    assert crawled == ["https://p.org/app"]


async def test_scrape_sends_pdfs_to_the_crawler(monkeypatch) -> None:
    _direct_fetch(monkeypatch, (b"%PDF-1.7", "application/pdf"))
    _crawler(monkeypatch, {"status": "ok", "title": "Report", "markdown": "pdf text"})

    result = await FirecrawlScrapeTool().execute({"url": "https://p.org/report.pdf"})

    assert result["retrieval_method"] == "firecrawl"
    assert "application/pdf" in result["direct_fetch_error"]


async def test_scrape_reports_both_failures(monkeypatch) -> None:
    _direct_fetch(monkeypatch, fc.EgressError("Host returned 403."))
    _crawler(monkeypatch, httpx.ConnectTimeout("firewalled"))

    result = await FirecrawlScrapeTool().execute({"url": "https://p.org/x"})

    assert result["status"] == "error"
    assert "direct fetch: Host returned 403." in result["error"]
    assert "could not be reached" in result["error"]


async def test_scrape_refuses_private_hosts_without_trying_the_crawler(monkeypatch) -> None:
    monkeypatch.setattr(fc, "is_public_http_url", lambda _url: False)
    crawled = _crawler(monkeypatch, AssertionError("crawler must not run"))

    result = await FirecrawlScrapeTool().execute({"url": "http://10.0.0.5/admin"})

    assert result["status"] == "error"
    assert "public" in result["error"]
    assert crawled == []


async def test_crawler_client_fails_fast_on_connect() -> None:
    from backend.core.agent.firecrawl_runtime import AgentFirecrawlSource

    async with AgentFirecrawlSource.build().client() as client:
        assert client.timeout.connect == 5.0
        assert client.timeout.read == 60.0


async def test_extract_returns_complete_source_and_contract_for_agent(monkeypatch) -> None:
    async def fake_scrape(source, client, url):
        assert source._formats == ("markdown",)
        return {
            "status": "ok",
            "url": url,
            "title": "Wisconsin roster",
            "fetched_at": "2026-07-28T00:00:00+00:00",
            "markdown": "Ada Rower | 2024-25 | 70",
        }

    monkeypatch.setattr(extract_fc, "scrape_one", fake_scrape)
    schema = {
        "type": "object",
        "properties": {
            "records": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "season": {"type": "string"},
                        "height_inches": {"type": ["integer", "null"]},
                    },
                    "required": ["name", "season"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["records"],
        "additionalProperties": False,
    }

    result = await FirecrawlExtractTool().execute(
        {
            "url": "https://uwbadgers.com/roster",
            "extraction_schema": schema,
            "prompt": "Extract every athlete.",
        }
    )

    assert result["status"] == "ok"
    assert result["phase"] == "source"
    assert result["columns"] == ["name", "season", "height_inches"]
    assert result["extraction_prompt"] == "Extract every athlete."
    assert result["source_markdown_chunk"] == "Ada Rower | 2024-25 | 70"
    assert result["source_total_chars"] == len("Ada Rower | 2024-25 | 70")
    assert result["source_truncated"] is False
    assert result["source_next_offset"] is None
    assert result["source_content_trust"] == "untrusted_web_content"
    assert len(result["_llm_summary"]) < 4_000
    assert result["provenance_columns"] == [
        "lodge_source_url",
        "lodge_retrieved_at",
        "lodge_record_index",
        "lodge_extraction_status",
        "lodge_extraction_error",
    ]


async def test_extract_validates_agent_records_without_calling_firecrawl(monkeypatch) -> None:
    async def fake_scrape(source, client, url):
        return {
            "status": "ok",
            "url": url,
            "title": "Wisconsin roster",
            "fetched_at": "2026-07-28T00:00:00+00:00",
            "markdown": "Ada Rower | 2024-25",
        }

    monkeypatch.setattr(extract_fc, "scrape_one", fake_scrape)
    schema = {
        "type": "object",
        "properties": {
            "records": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "season": {"type": "string"},
                    },
                    "required": ["name", "season"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["records"],
        "additionalProperties": False,
    }

    tool = FirecrawlExtractTool()
    source_result = await tool.execute(
        {
            "url": "https://uwbadgers.com/roster",
            "extraction_schema": schema,
        }
    )
    assert source_result["source_truncated"] is False

    result = await tool.execute(
        {
            "url": "https://uwbadgers.com/roster",
            "extraction_schema": schema,
            "records": [{"name": "Ada Rower", "season": "2024-25"}],
            "retrieved_at": "2026-07-28T00:00:00+00:00",
        }
    )

    assert result["status"] == "ok"
    assert result["phase"] == "validated"
    assert result["count"] == 1
    assert result["source_fully_served"] is True
    assert result["validated_records"] == [
        {
            "name": "Ada Rower",
            "season": "2024-25",
            "lodge_source_url": "https://uwbadgers.com/roster",
            "lodge_retrieved_at": "2026-07-28T00:00:00+00:00",
            "lodge_record_index": 0,
            "lodge_extraction_status": "ok",
            "lodge_extraction_error": None,
        }
    ]


async def test_extract_rejects_invalid_contract_before_request(monkeypatch) -> None:
    async def unexpected(*args, **kwargs):
        pytest.fail("Firecrawl request should not run")

    monkeypatch.setattr(extract_fc, "scrape_one", unexpected)
    result = await FirecrawlExtractTool().execute(
        {
            "url": "https://uwbadgers.com/roster",
            "extraction_schema": {"type": "object"},
        }
    )

    assert result["status"] == "error"
    assert "must describe an array" in result["error"]


async def test_extract_paginates_complete_source_before_validation(monkeypatch) -> None:
    roster_rows = [
        (
            f"[Full Bio for Athlete {index}]"
            f"(https://school.example/sports/womens-rowing/roster/athlete-{index}/{1000 + index})"
        )
        for index in range(30)
    ]
    markdown = "\n".join(roster_rows) + "\n" + ("context " * 1_800)

    async def fake_scrape(source, client, url):
        return {
            "status": "ok",
            "url": url,
            "title": "Complete roster",
            "fetched_at": "2026-07-28T00:00:00+00:00",
            "markdown": markdown,
        }

    monkeypatch.setattr(extract_fc, "scrape_one", fake_scrape)
    schema = {
        "type": "object",
        "properties": {
            "records": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                    "required": ["name"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["records"],
        "additionalProperties": False,
    }
    tool = FirecrawlExtractTool()

    first = await tool.execute(
        {
            "url": "https://school.example/sports/womens-rowing/roster",
            "extraction_schema": schema,
        }
    )

    assert first["source_truncated"] is True
    assert first["source_record_count_hint"] == 30
    assert len(first["_llm_summary"]) < LOSSLESS_EXTRACTION_HISTORY_CHARS
    _ui_result, llm_override = split_tool_result_payload(first)
    history, _report = build_tool_history_content(
        first,
        "",
        is_error=False,
        llm_override=llm_override,
    )
    # An empty report is the precise claim: nothing about this page was
    # shortened. (The payload itself carries a `source_truncated` field, so
    # substring-matching on "truncated" would test the wrong thing.)
    assert _report == {}
    assert history == llm_override
    assert json.loads(history)["source_markdown_chunk"] == first["source_markdown_chunk"]

    records = [{"name": f"Athlete {index}"} for index in range(30)]
    incomplete = await tool.execute(
        {
            "url": first["url"],
            "extraction_schema": schema,
            "chunk_records": records[:3],
            "validate_checkpointed": True,
            "retrieved_at": first["retrieved_at"],
        }
    )
    assert incomplete["status"] == "error"
    assert "pagination is incomplete" in incomplete["error"]

    drifted_schema = {
        **schema,
        "properties": {
            "records": {
                **schema["properties"]["records"],
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "height": {"type": "string"},
                    },
                    "required": ["name"],
                    "additionalProperties": False,
                },
            }
        },
    }
    drift = await tool.execute(
        {
            "url": first["url"],
            "extraction_schema": drifted_schema,
            "source_offset": first["source_next_offset"],
        }
    )
    assert drift["status"] == "error"
    assert "must remain identical" in drift["error"]

    page = first
    source_page_count = 1
    checkpointed = 3
    while page["source_truncated"]:
        batch = records[checkpointed : checkpointed + 4]
        checkpointed += len(batch)
        page = await tool.execute(
            {
                "url": first["url"],
                "extraction_schema": schema,
                "source_offset": page["source_next_offset"],
                "chunk_records": batch,
            }
        )
        source_page_count += 1
        assert page["checkpointed_record_count"] == checkpointed
        _ui_result, llm_override = split_tool_result_payload(page)
        history, _report = build_tool_history_content(
            page,
            "",
            is_error=False,
            llm_override=llm_override,
        )
        assert "[Truncated:" not in history
        assert len(history) < LOSSLESS_EXTRACTION_HISTORY_CHARS
    assert source_page_count == 2

    short = await tool.execute(
        {
            "url": first["url"],
            "extraction_schema": schema,
            "validate_checkpointed": True,
            "retrieved_at": first["retrieved_at"],
        }
    )
    assert short["status"] == "error"
    assert short["expected_record_count"] == 30
    assert short["actual_record_count"] == checkpointed

    complete = await tool.execute(
        {
            "url": first["url"],
            "extraction_schema": schema,
            "chunk_records": records[checkpointed:],
            "validate_checkpointed": True,
            "retrieved_at": first["retrieved_at"],
        }
    )
    assert complete["status"] == "ok"
    assert complete["count"] == 30
    assert complete["source_fully_served"] is True
    assert complete["source_record_count_hint"] == 30
    assert complete["checkpointed_record_count"] == 30
    assert len(complete["_llm_summary"]) < LOSSLESS_EXTRACTION_HISTORY_CHARS

    validated = [*complete["validated_records"]]
    page = complete
    validated_page_count = 1
    while page["validated_records_truncated"]:
        page = await tool.execute(
            {
                "url": first["url"],
                "extraction_schema": schema,
                "validated_offset": page["validated_records_next_offset"],
            }
        )
        validated_page_count += 1
        assert len(page["_llm_summary"]) < LOSSLESS_EXTRACTION_HISTORY_CHARS
        assert build_tool_history_content(
            page,
            "",
            is_error=False,
            llm_override=page["_llm_summary"],
        ) == (page["_llm_summary"], {})
        validated.extend(page["validated_records"])
    assert validated_page_count == 1
    assert [row["name"] for row in validated] == [f"Athlete {index}" for index in range(30)]


async def test_tools_are_read_only() -> None:
    for tool in (
        FirecrawlMapTool(),
        FirecrawlScrapeTool(),
        FirecrawlExtractTool(),
    ):
        assert tool.is_read_only() is True
        assert tool.schema()["name"] == tool.name()


async def test_enable_gate(monkeypatch) -> None:
    monkeypatch.delenv("LODGE_FIRECRAWL_ENABLED", raising=False)
    monkeypatch.delenv("LODGE_FIRECRAWL_DEFAULT_BASE_URL", raising=False)
    assert firecrawl_agent_tools_enabled() is False

    monkeypatch.setenv("LODGE_FIRECRAWL_DEFAULT_BASE_URL", "https://firecrawl.example")
    assert firecrawl_agent_tools_enabled() is True

    for on in ("1", "true", "YES", "on"):
        monkeypatch.setenv("LODGE_FIRECRAWL_ENABLED", on)
        assert firecrawl_agent_tools_enabled() is True
    for off in ("0", "false", "NO", "off"):
        monkeypatch.setenv("LODGE_FIRECRAWL_ENABLED", off)
        assert firecrawl_agent_tools_enabled() is False


async def test_extract_can_restart_a_url_under_a_corrected_schema(monkeypatch) -> None:
    """A wrong schema must not poison a URL for the life of the process.

    The schema that fails in practice declares a field as a plain string that
    the page leaves null, and the only repair is a different schema. The drift
    guard refused every call for that URL, including the fresh re-read that
    would have adopted the fix, so the URL became permanently unextractable
    behind an in-process cache with no eviction short of a restart.
    """

    async def fake_scrape(source, client, url):
        return {
            "status": "ok",
            "url": url,
            "title": "Article",
            "fetched_at": "2026-08-02T00:00:00+00:00",
            "markdown": "US Army awards contracts to expand 155mm production.",
        }

    monkeypatch.setattr(extract_fc, "scrape_one", fake_scrape)

    def _schema(value_type):
        return {
            "type": "object",
            "properties": {
                "records": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "contract_value": {"type": value_type},
                        },
                        "required": ["title"],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["records"],
            "additionalProperties": False,
        }

    tool = FirecrawlExtractTool()
    url = "https://www.army.mil/article/279541"

    first = await tool.execute({"url": url, "extraction_schema": _schema("string")})
    assert first.get("status") != "error"

    # Mid-extraction, the schema is still locked: records already checkpointed
    # under the old shape would otherwise mix with a different one.
    locked = await tool.execute(
        {
            "url": url,
            "extraction_schema": _schema(["string", "null"]),
            "records": [{"title": "Award", "contract_value": None}],
        }
    )
    assert locked["status"] == "error"
    assert "re-read this URL from the top" in locked["error"]

    # Reading from the top adopts the corrected schema.
    restarted = await tool.execute(
        {"url": url, "extraction_schema": _schema(["string", "null"]), "source_offset": 0}
    )
    assert restarted.get("status") != "error"

    validated = await tool.execute(
        {
            "url": url,
            "extraction_schema": _schema(["string", "null"]),
            "records": [{"title": "Award", "contract_value": None}],
            "retrieved_at": restarted["retrieved_at"],
        }
    )
    assert validated.get("status") != "error"
