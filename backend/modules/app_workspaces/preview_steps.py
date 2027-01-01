"""What the agent does in the app it is looking at: click, type, choose, press, scroll.

A preview shows an app's first screen. Everything behind a click (a record's
page, a tab, a filter, an empty search) was built and never seen. The agent
sends steps with a preview run, the operator's browser performs them, and the
report describes the screen that is left.
"""

from __future__ import annotations

from typing import Any

MAX_STEPS = 12
MAX_STEP_CHARS = 200
STEP_KINDS = ("click", "type", "choose", "press", "scroll")
#: Steps that need words to put in besides what they act on.
_WITH_TEXT = frozenset({"type", "choose"})

STEPS_SCHEMA: dict[str, Any] = {
    "type": "array",
    "maxItems": MAX_STEPS,
    "description": (
        "With run_preview or run_after: use the app before it is inspected, in order, so you "
        "see the screens behind the first one. `on` is what a person would point at: the "
        "visible text of a button, tab, row or link, or a field's label or placeholder. A CSS "
        "selector works too. "
        "click presses it; type replaces a field's contents with `text`; choose picks the option "
        "named `text`; press sends the key named in `on`, such as Enter or Escape; scroll "
        "brings it into view. The app cannot save anything while steps run. Look at one screen "
        "per run; the same revision can be run again with other steps."
    ),
    "items": {
        "type": "object",
        "properties": {
            "do": {"type": "string", "enum": list(STEP_KINDS)},
            "on": {"type": "string", "maxLength": MAX_STEP_CHARS},
            "text": {"type": "string", "maxLength": MAX_STEP_CHARS},
        },
        "required": ["do", "on"],
        "additionalProperties": False,
    },
}


def parse_steps(raw: Any) -> list[dict[str, str]]:
    """The steps to run, or a ``ValueError`` that says which one is wrong."""

    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_STEPS:
        raise ValueError(f"steps must be a list of at most {MAX_STEPS} steps")
    steps: list[dict[str, str]] = []
    for number, item in enumerate(raw, start=1):
        if not isinstance(item, dict) or item.get("do") not in STEP_KINDS:
            raise ValueError(f"step {number}: do must be one of {', '.join(STEP_KINDS)}")
        step = {"do": item["do"]}
        for field in ("on", "text"):
            value = item.get(field)
            if value is None:
                continue
            if not isinstance(value, str) or len(value) > MAX_STEP_CHARS:
                raise ValueError(
                    f"step {number}: {field} must be text of at most {MAX_STEP_CHARS} characters"
                )
            step[field] = value
        if not step.get("on", "").strip():
            raise ValueError(f"step {number}: on must name what to {step['do']}")
        if step["do"] in _WITH_TEXT and "text" not in step:
            raise ValueError(f"step {number}: {step['do']} needs text")
        steps.append(step)
    return steps


def normalize_step_results(raw: Any) -> list[dict[str, Any]]:
    """Bound what the browser says happened to each step."""

    if not isinstance(raw, list):
        return []
    results: list[dict[str, Any]] = []
    for item in raw[:MAX_STEPS]:
        if not isinstance(item, dict):
            continue
        result: dict[str, Any] = {
            "step": str(item.get("step", ""))[: 2 * MAX_STEP_CHARS],
            "ok": item.get("ok") is True,
        }
        if item.get("problem"):
            result["problem"] = str(item["problem"])[:2_000]
        results.append(result)
    return results


__all__ = ["MAX_STEPS", "STEPS_SCHEMA", "STEP_KINDS", "normalize_step_results", "parse_steps"]
