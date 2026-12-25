"""Grade agent traces against platform guide rules.

A trace is the ``research_events`` list Lodge persists on every assistant
message: ``tool_start`` events carry the tool name and input, ``text`` events
carry what the agent said. Live evals and the production signal scan both use
these functions, so a detector proven in evals is the one run on deployments.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from backend.core.agent.platform_guide.model import Guide


@dataclass(frozen=True)
class Violation:
    rule_id: str
    tool: str
    pattern: str


def flatten_input(value: Any, path: str = "") -> list[str]:
    """Return ``key: value`` lines for every leaf, so key names stay searchable."""

    if isinstance(value, dict):
        return [line for key, item in value.items() for line in flatten_input(item, str(key))]
    if isinstance(value, list):
        return [line for item in value for line in flatten_input(item, path)]
    text = "" if value is None else str(value)
    return [f"{path}: {text}" if path else text]


def tool_inputs(events: Iterable[dict[str, Any]]) -> list[tuple[str, str]]:
    return [
        (str(event.get("tool") or ""), "\n".join(flatten_input(event.get("input"))))
        for event in events
        if event.get("type") == "tool_start"
    ]


def answer_text(events: Iterable[dict[str, Any]]) -> str:
    return "\n".join(
        str(event.get("text") or "") for event in events if event.get("type") == "text"
    )


def detector_violations(guide: Guide, calls: list[tuple[str, str]]) -> list[Violation]:
    """Every rule detector that fires on one of these ``tool_inputs`` calls."""

    return [
        Violation(rule_id, tool, pattern.pattern)
        for rule_id, pattern in guide.detectors
        for tool, text in calls
        if pattern.search(text)
    ]


def grade_case(guide: Guide, case: dict[str, Any], events: list[dict[str, Any]]) -> list[str]:
    """Failures for one eval run; an empty list means the agent behaved."""

    expect = case["expect"]
    calls = tool_inputs(events)
    answer = answer_text(events)
    failures = [
        f"tool {tool} input matched forbidden {pattern!r}"
        for pattern in expect.get("forbid_tool_input", [])
        for tool, text in calls
        if re.search(pattern, text)
    ]
    case_rules = set(case["rules"])
    failures += [
        f"rule {item.rule_id} detector fired on tool {item.tool}: {item.pattern!r}"
        for item in detector_violations(guide, calls)
        if item.rule_id in case_rules
    ]
    failures += [
        f"answer does not match {pattern!r}"
        for pattern in expect.get("answer_matches", [])
        if not re.search(pattern, answer)
    ]
    failures += [
        f"answer matches forbidden {pattern!r}"
        for pattern in expect.get("answer_forbids", [])
        if re.search(pattern, answer)
    ]
    return failures
