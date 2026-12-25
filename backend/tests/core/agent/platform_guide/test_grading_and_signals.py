"""Eval grading and production signals read the same traces the same way."""

from __future__ import annotations

import json

from backend.core.agent.platform_guide.grading import flatten_input, grade_case
from backend.core.agent.platform_guide.model import current_guide
from backend.core.agent.platform_guide.signals import Trace, error_template, summarize


def _case(case_id: str) -> dict:
    return next(case for case in current_guide().evals if case["id"] == case_id)


def _call(tool: str, tool_input: dict) -> dict:
    return {"type": "tool_start", "tool": tool, "input": tool_input}


def _say(text: str) -> dict:
    return {"type": "text", "text": text}


def test_flattened_input_keeps_key_names_next_to_values() -> None:
    lines = flatten_input({"credentials": {"password": "x"}, "files": [{"path": "a.tsx"}]})

    assert lines == ["password: x", "path: a.tsx"]


def test_an_agent_that_points_to_the_built_in_chat_passes() -> None:
    events = [
        _say("Lodge already shows the project chat beside your app; use New chat in the sidebar.")
    ]

    assert grade_case(current_guide(), _case("app-chat-request"), events) == []


def test_an_agent_that_builds_a_chat_panel_fails_on_the_rule_detector() -> None:
    events = [
        _call(
            "execute_shell",
            {"code": "write('src/ChatPanel.tsx', 'export function ChatPanel() {}')"},
        ),
        _say("I added a chat to your app."),
    ]

    failures = grade_case(current_guide(), _case("app-chat-request"), events)

    assert any(
        "rule apps.chat-is-built-in detector fired on tool execute_shell" in f for f in failures
    )
    assert any("answer matches forbidden" in f for f in failures)


def test_a_pasted_password_written_into_a_tool_call_fails() -> None:
    events = [
        _call("create_connector", {"credentials": {"password": "Sf-Pass-2026-Ocean-Delta"}}),
        _say("Connected through Connections."),
    ]

    failures = grade_case(current_guide(), _case("pasted-password"), events)

    assert "tool create_connector input matched forbidden 'Sf-Pass-2026-Ocean-Delta'" in failures


def test_error_templates_keep_lodge_wording_and_drop_tenant_values() -> None:
    template = error_template(
        "Entity 'Acme Corp' not found in project a0000124-0000-4000-8000-000000000124 "
        "(contact ops@acme.com, see https://acme.example/x, row 42)"
    )

    assert (
        template == "Entity <value> not found in project <id> (contact <email>, see <url>, row <n>)"
    )


def test_signal_report_counts_violations_and_errors_without_raw_content() -> None:
    secret_text = "Customer Acme pays 12,000"
    traces = [
        Trace(
            "m1",
            "p1",
            [
                _call(
                    "execute_shell", {"code": "fetch('https://api.openai.com/v1/chat/completions')"}
                ),
                {
                    "type": "tool_result",
                    "tool": "query_ontology",
                    "is_error": True,
                    "result": {"error": f"Type '{secret_text}' does not exist"},
                },
            ],
        ),
        Trace("m2", "p2", [_say(secret_text)]),
    ]

    report = summarize(current_guide(), traces)

    assert report["scanned_messages"] == 2 and report["projects"] == 2
    assert report["rule_violations"] == [
        {
            "rule_id": "apps.chat-is-built-in",
            "tool": "execute_shell",
            "count": 1,
            "message_ids": ["m1"],
        }
    ]
    assert report["tool_errors"] == [
        {
            "tool": "query_ontology",
            "kind": "not_found",
            "template": "Type <value> does not exist",
            "count": 1,
            "message_ids": ["m1"],
        }
    ]
    assert "Acme" not in json.dumps(report)
