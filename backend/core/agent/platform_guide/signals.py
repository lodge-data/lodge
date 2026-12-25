"""Turn production agent traces into de-identified guide signals.

The report names rules, tools, error kinds and redacted error templates, plus
the internal ids an authorized operator needs to open a transcript. It never
carries prompts, answers or tool inputs. Error templates replace quoted values,
ids, emails, URLs, paths and numbers, but an unquoted value inside an error
message (a bare entity or column name) can survive, so the report is handled
like the production data it came from: only people with production access
read it.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable

from backend.core.agent.loop.tool_errors import normalize_tool_error
from backend.core.agent.platform_guide.grading import detector_violations, tool_inputs
from backend.core.agent.platform_guide.model import Guide

_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"https?://[^\s,;)\]'\"]+"), "<url>"),
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "<email>"),
    (
        re.compile(
            r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
        ),
        "<id>",
    ),
    (re.compile(r"(['\"`]).*?\1"), "<value>"),
    (re.compile(r"(?<![\w<])/[\w./-]+"), "<path>"),
    (re.compile(r"\b\d[\d,.:]*\b"), "<n>"),
    (re.compile(r"\s+"), " "),
)


def error_template(message: str) -> str:
    """Strip every value a tenant could have supplied, keeping Lodge's own wording."""

    for pattern, replacement in _REDACTIONS:
        message = pattern.sub(replacement, message)
    return message.strip()


@dataclass(frozen=True)
class Trace:
    message_id: str
    project_id: str
    events: list[dict[str, Any]]


def summarize(guide: Guide, traces: Iterable[Trace]) -> dict[str, Any]:
    violations: dict[tuple[str, str], list[str]] = defaultdict(list)
    errors: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    scanned = 0
    projects: set[str] = set()
    for trace in traces:
        scanned += 1
        projects.add(trace.project_id)
        for item in detector_violations(guide, tool_inputs(trace.events)):
            violations[(item.rule_id, item.tool)].append(trace.message_id)
        for event in trace.events:
            if event.get("type") != "tool_result" or not event.get("is_error"):
                continue
            error = normalize_tool_error(event.get("result"))
            kind = error.get("error_kind") or "unclassified"
            key = (str(event.get("tool") or ""), kind, error_template(error["error"]))
            errors[key].append(trace.message_id)
    return {
        "scanned_messages": scanned,
        "projects": len(projects),
        "rules_without_detector": [rule["id"] for rule in guide.rules if not rule.get("detect")],
        "rule_violations": [
            {"rule_id": rule_id, "tool": tool, "count": len(ids), "message_ids": ids}
            for (rule_id, tool), ids in sorted(violations.items(), key=lambda kv: -len(kv[1]))
        ],
        "tool_errors": [
            {
                "tool": tool,
                "kind": kind,
                "template": template,
                "count": len(ids),
                "message_ids": ids,
            }
            for (tool, kind, template), ids in sorted(errors.items(), key=lambda kv: -len(kv[1]))
        ],
    }
