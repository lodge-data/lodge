"""The model's copy of a tool result must stay parseable and reachable."""

from __future__ import annotations

import json

import pytest

from backend.core.agent.loop.model_payload import (
    PageSpec,
    TruncationPolicy,
    approx_token_count,
    bound_model_tool_result,
    formatted_truncate_text,
    page_envelope,
    truncate_middle,
)


def _result(payload: dict) -> tuple[dict, str]:
    return payload, json.dumps(payload)


def test_under_budget_payload_is_returned_untouched() -> None:
    parsed, raw = _result({"ok": True, "changes": [{"id": 1}]})
    content, report = bound_model_tool_result(
        parsed, raw, policy=TruncationPolicy(tokens=1_000), tool_name="t"
    )
    assert content == raw
    assert report == {}


def test_structured_result_stays_valid_json_when_bounded() -> None:
    """The original bug: a lexical cut handed the model unparseable JSON."""

    parsed, raw = _result(
        {"ok": True, "changes": [{"id": i, "name": "x" * 200} for i in range(200)]}
    )
    content, report = bound_model_tool_result(
        parsed, raw, policy=TruncationPolicy(tokens=500), tool_name="control_branch"
    )
    decoded = json.loads(content)
    assert decoded["ok"] is True
    assert decoded["truncated"] is True
    assert report["shape"] == "structured"
    assert len(decoded["changes"]) < 200


def test_bounded_payload_reports_the_real_total_not_the_page_length() -> None:
    parsed, raw = _result(
        {"changes": [{"id": i, "name": "x" * 200} for i in range(300)]}
    )
    content, _report = bound_model_tool_result(
        parsed, raw, policy=TruncationPolicy(tokens=400), tool_name="control_branch"
    )
    decoded = json.loads(content)
    assert decoded["_truncated"]["changes"]["total"] == 300
    assert decoded["_truncated"]["changes"]["shown"] == len(decoded["changes"])


def test_declared_paging_yields_a_next_page_call() -> None:
    parsed, raw = _result(
        {"changes": [{"id": i, "name": "x" * 200} for i in range(300)]}
    )
    content, _report = bound_model_tool_result(
        parsed,
        raw,
        policy=TruncationPolicy(tokens=400),
        tool_name="control_project_branch",
        tool_input={"action": "inspect", "kinds": ["entity"], "offset": 40},
        paged={
            "changes": PageSpec(
                path="changes", carry_params=("action", "kinds")
            )
        },
    )
    handle = json.loads(content)["_truncated"]["changes"]["retrieve_with"]
    shown = json.loads(content)["_truncated"]["changes"]["shown"]
    assert handle["tool"] == "control_project_branch"
    # Offset advances from where this page started, not from zero, and the
    # filters are carried so the next page is the same collection.
    assert handle["input"]["offset"] == 40 + shown
    assert handle["input"]["kinds"] == ["entity"]
    assert handle["input"]["action"] == "inspect"


def test_undeclared_paging_is_reported_as_unreachable_not_silently_dropped() -> None:
    parsed, raw = _result({"rows": [{"v": "y" * 300} for _ in range(200)]})
    content, _report = bound_model_tool_result(
        parsed, raw, policy=TruncationPolicy(tokens=300), tool_name="legacy_tool"
    )
    entry = json.loads(content)["_truncated"]["rows"]
    assert entry["recoverable"] is False
    assert "cannot page" in json.loads(content)["_truncation_note"]


def test_small_collection_is_not_starved_by_a_huge_sibling() -> None:
    """A 3-item conflict list must survive next to a 5,000-row table."""

    parsed, raw = _result(
        {
            "conflicts": [{"id": f"c{i}"} for i in range(3)],
            "rows": [{"v": "z" * 100} for _ in range(5_000)],
        }
    )
    content, _report = bound_model_tool_result(
        parsed, raw, policy=TruncationPolicy(tokens=800), tool_name="t"
    )
    decoded = json.loads(content)
    assert len(decoded["conflicts"]) == 3
    assert "conflicts" not in decoded["_truncated"]
    assert decoded["_truncated"]["rows"]["total"] == 5_000


def test_bounded_output_respects_the_budget() -> None:
    parsed, raw = _result(
        {"changes": [{"id": i, "name": "x" * 500} for i in range(400)]}
    )
    policy = TruncationPolicy(tokens=600)
    content, _report = bound_model_tool_result(
        parsed, raw, policy=policy, tool_name="t"
    )
    assert len(content) <= policy.byte_budget()


def test_text_result_keeps_head_and_tail_with_total_up_front() -> None:
    text = "\n".join(f"line {i}" for i in range(2_000))
    content, report = bound_model_tool_result(
        text, text, policy=TruncationPolicy(tokens=100), tool_name="run_shell"
    )
    assert content.startswith("Total output lines: 2000")
    assert "line 0" in content
    # The tail is where a stack trace's actual exception lives.
    assert "line 1999" in content
    assert report["shape"] == "text"


def test_truncate_middle_keeps_both_ends() -> None:
    text = "A" * 100 + "B" * 100 + "C" * 100
    out = truncate_middle(text, TruncationPolicy(tokens=25))
    assert out.startswith("A")
    assert out.endswith("C")
    assert "truncated" in out


def test_formatted_truncate_text_is_a_noop_under_budget() -> None:
    assert formatted_truncate_text("short", TruncationPolicy(tokens=100)) == "short"


@pytest.mark.parametrize(
    ("total", "offset", "returned", "expected_next"),
    [(100, 0, 10, 10), (100, 90, 10, None), (5, 0, 5, None), (0, 0, 0, None)],
)
def test_page_envelope_advertises_the_next_page_only_when_one_exists(
    total: int, offset: int, returned: int, expected_next: int | None
) -> None:
    envelope = page_envelope(total=total, offset=offset, returned=returned)
    assert envelope["total"] == total
    assert envelope.get("next_offset") == expected_next


def test_policy_reserves_committed_cost_before_truncating() -> None:
    policy = TruncationPolicy(tokens=100)
    assert policy.with_reserved(200).tokens == 50


def test_approx_token_count_matches_the_four_bytes_per_token_estimate() -> None:
    assert approx_token_count("") == 0
    assert approx_token_count("abcd") == 1
    assert approx_token_count("abcde") == 2


def test_a_tools_own_page_counts_are_resynced_when_the_bound_shortens_it() -> None:
    """A stale cursor skips exactly the items the bound dropped.

    The tool sized a 20-item page and published next_offset=20. If the bound
    then keeps only 6 and leaves the envelope alone, an agent paging from 20
    never sees items 6..19 and has no way to know they existed -- silent data
    loss wearing the costume of correct pagination.
    """

    parsed, raw = _result(
        {
            "changes": [{"id": i, "name": "x" * 300} for i in range(20)],
            "change_page": {"total": 56, "offset": 0, "returned": 20, "next_offset": 20},
        }
    )
    content, _report = bound_model_tool_result(
        parsed,
        raw,
        policy=TruncationPolicy(tokens=400),
        tool_name="control_project_branch",
        tool_input={"action": "inspect"},
        paged={
            "changes": PageSpec(path="changes", envelope_path="change_page")
        },
    )
    decoded = json.loads(content)
    kept = len(decoded["changes"])
    assert kept < 20
    assert decoded["change_page"]["returned"] == kept
    assert decoded["change_page"]["next_offset"] == kept
    # The whole-collection total is untouched: it was never a claim about
    # this page.
    assert decoded["change_page"]["total"] == 56


def test_resync_drops_the_cursor_when_the_shortened_page_still_reaches_the_end() -> None:
    parsed, raw = _result(
        {
            "changes": [{"id": i, "name": "x" * 300} for i in range(20)],
            "change_page": {"total": 20, "offset": 0, "returned": 20},
        }
    )
    content, _report = bound_model_tool_result(
        parsed,
        raw,
        policy=TruncationPolicy(tokens=400),
        tool_name="t",
        paged={"changes": PageSpec(path="changes", envelope_path="change_page")},
    )
    decoded = json.loads(content)
    # Shortened below the total, so a cursor now exists where none did.
    assert decoded["change_page"]["next_offset"] == len(decoded["changes"])
