"""What a tool result contributes to history is paid once per remaining turn.

History is re-sent on every loop iteration, so a run's input cost is the
integral of history size. A run with many tool calls can spend far more on
re-sent raw tool text than on the output it produces.

Bounding at write time is deliberate: prompt caching matches on a stable
prefix, so appending smaller messages still hits the cache, whereas rewriting
older messages to shrink them would invalidate everything after the edit and
cost more than it saved.
"""

from __future__ import annotations

import json

import pytest

from backend.core.agent.loop.messages import (
    DOCUMENT_READ_HISTORY_CHARS,
    LOSSLESS_EXTRACTION_HISTORY_CHARS,
    TOOL_RESULT_HISTORY_CHARS,
    build_tool_history_content,
)
from backend.core.agent.loop.model_payload import PageSpec

pytestmark = pytest.mark.unit


def test_structured_results_stay_parseable_and_state_their_true_size() -> None:
    payload = {"rows": [{"value": "x" * 200} for _ in range(200)]}
    raw = json.dumps(payload)
    assert len(raw) > TOOL_RESULT_HISTORY_CHARS

    content, report = build_tool_history_content(
        payload, raw, is_error=False, llm_override=None, tool_name="rows_tool"
    )

    assert len(content) <= TOOL_RESULT_HISTORY_CHARS
    # A lexical cut used to hand the model mid-token JSON it could not parse.
    decoded = json.loads(content)
    # The agent must know the rest exists so it can re-query rather than
    # assume it saw everything -- and must see the *real* total, not the
    # page length.
    assert decoded["_truncated"]["rows"]["total"] == 200
    assert decoded["_truncated"]["rows"]["shown"] == len(decoded["rows"])
    assert report["shape"] == "structured"


def test_a_tool_that_cannot_page_says_so_instead_of_dropping_silently() -> None:
    payload = {"rows": [{"value": "x" * 200} for _ in range(200)]}
    raw = json.dumps(payload)

    content, report = build_tool_history_content(
        payload, raw, is_error=False, llm_override=None, tool_name="rows_tool"
    )

    assert report["collections"]["rows"]["recoverable"] is False
    assert "cannot page" in json.loads(content)["_truncation_note"]


def test_a_declared_collection_carries_the_call_that_returns_the_rest() -> None:
    payload = {"rows": [{"value": "x" * 200} for _ in range(200)]}
    raw = json.dumps(payload)

    content, _report = build_tool_history_content(
        payload,
        raw,
        is_error=False,
        llm_override=None,
        tool_name="rows_tool",
        tool_input={"table": "invoices"},
        paged={"rows": PageSpec(path="rows", carry_params=("table",))},
    )

    handle = json.loads(content)["_truncated"]["rows"]["retrieve_with"]
    assert handle["tool"] == "rows_tool"
    assert handle["input"]["table"] == "invoices"
    assert handle["input"]["offset"] == json.loads(content)["_truncated"]["rows"]["shown"]


def test_document_reads_keep_the_large_budget() -> None:
    text = "y" * 20_000
    payload = {"text": text, "total_chars": len(text)}
    raw = json.dumps(payload)

    content, _report = build_tool_history_content(payload, raw, is_error=False, llm_override=None)

    # The document text IS the deliverable; it must not be cut to the
    # structured-result budget.
    assert content == raw
    assert DOCUMENT_READ_HISTORY_CHARS > TOOL_RESULT_HISTORY_CHARS


def test_oversized_text_keeps_its_tail_where_the_error_lives() -> None:
    text = "\n".join(f"line {i}" for i in range(5_000)) + "\nFATAL: disk full"
    payload = {"text": text, "total_chars": len(text)}
    raw = json.dumps(payload)
    assert len(raw) > DOCUMENT_READ_HISTORY_CHARS

    content, report = build_tool_history_content(payload, raw, is_error=False, llm_override=None)

    assert content.startswith("Total output lines:")
    assert "FATAL: disk full" in content
    assert report["recoverable"] is False


@pytest.mark.parametrize("phase", ["source", "validated"])
def test_lossless_extraction_pages_are_never_silently_truncated(phase: str) -> None:
    payload = {
        "status": "ok",
        "phase": phase,
        "source_sha256": "a" * 64,
        "source_markdown_chunk": '"\\\n' * 3_000,
    }
    raw = json.dumps(payload, ensure_ascii=False)
    assert TOOL_RESULT_HISTORY_CHARS < len(raw) < LOSSLESS_EXTRACTION_HISTORY_CHARS

    content, _report = build_tool_history_content(payload, raw, is_error=False, llm_override=raw)

    assert content == raw
    assert "truncated" not in content


def test_small_results_pass_through_untouched() -> None:
    payload = {"ok": True}
    raw = json.dumps(payload)
    content, report = build_tool_history_content(payload, raw, is_error=False, llm_override=None)
    assert content == raw
    assert report == {}


def test_tool_call_provenance_is_visible_in_model_history() -> None:
    payload = {
        "status": "ok",
        "provider": "ddgs",
        "retrieved_at": "2026-08-04T22:03:44Z",
    }

    content, report = build_tool_history_content(
        payload,
        json.dumps(payload),
        is_error=False,
        llm_override=None,
        tool_name="web_search",
        tool_input={"query": '"Eloise Arkwell" track'},
        tool_call_id="call_web_search_123",
    )

    decoded = json.loads(content)
    assert decoded["status"] == "ok"
    assert decoded["_agent_runtime"] == {
        "tool_name": "web_search",
        "tool_call_id": "call_web_search_123",
    }
    assert report == {}


def test_tool_call_provenance_survives_structured_bounding() -> None:
    payload = {"status": "ok", "results": [{"value": "x" * 500} for _ in range(40)]}

    content, report = build_tool_history_content(
        payload,
        json.dumps(payload),
        is_error=False,
        llm_override=None,
        tool_name="firecrawl_search",
        tool_input={"query": '"Mina Schiller" volleyball'},
        paged={"results": PageSpec(path="results")},
        tool_budget_tokens=300,
        tool_call_id="call_page_search_456",
    )

    decoded = json.loads(content)
    assert decoded["_agent_runtime"]["tool_call_id"] == "call_page_search_456"
    assert report["collections"]["results"]["total"] == 40


def test_tool_call_provenance_is_added_to_model_override() -> None:
    content, report = build_tool_history_content(
        {"status": "ok"},
        '{"status":"ok"}',
        is_error=False,
        llm_override="Readable result",
        tool_name="custom_tool",
        tool_call_id="call_override_789",
    )

    assert "Readable result" in content
    assert '"tool_call_id": "call_override_789"' in content
    assert report == {}


def test_tool_call_provenance_is_added_to_plain_text_result() -> None:
    content, report = build_tool_history_content(
        "plain result",
        "plain result",
        is_error=False,
        llm_override=None,
        tool_name="plain_tool",
        tool_call_id="call_plain_012",
    )

    assert content.startswith("plain result\n\nAgent runtime provenance:")
    assert '"tool_call_id": "call_plain_012"' in content
    assert report == {}


def test_errors_are_preserved_for_self_correction() -> None:
    # Error text is how the agent corrects itself; it is short by nature and
    # must survive intact.
    message = "connector_type 'http_dataset' is registered, but config: unknown keys"
    payload = {"error": message}
    raw = json.dumps(payload)

    content, _report = build_tool_history_content(payload, raw, is_error=True, llm_override=None)

    assert message in content
