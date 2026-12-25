"""Validation for the agent's lightweight progress checklist."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

MAX_PLAN_ITEMS = 50
MAX_PLAN_STEP_CHARS = 500
MAX_PLAN_EXPLANATION_CHARS = 1_000


def build_plan_state(tool_input: dict[str, Any], *, goal_id: str | None) -> dict[str, Any] | str:
    unknown = set(tool_input) - {"explanation", "plan"}
    if unknown:
        return f"unsupported plan fields: {', '.join(sorted(unknown))}"

    raw_plan = tool_input.get("plan")
    if not isinstance(raw_plan, list) or not raw_plan:
        return "plan must contain at least one checklist item"
    if len(raw_plan) > MAX_PLAN_ITEMS:
        return f"plan may contain at most {MAX_PLAN_ITEMS} checklist items"

    plan: list[dict[str, str]] = []
    in_progress_count = 0
    for item in raw_plan:
        if not isinstance(item, dict):
            return "each plan item must be an object"
        unknown_item_fields = set(item) - {"step", "status"}
        if unknown_item_fields:
            return f"unsupported plan item fields: {', '.join(sorted(unknown_item_fields))}"
        step = str(item.get("step") or "").strip()
        status = str(item.get("status") or "").strip()
        if not step:
            return "each plan item must include a non-empty step"
        if len(step) > MAX_PLAN_STEP_CHARS:
            return f"plan steps must be {MAX_PLAN_STEP_CHARS} characters or fewer"
        if status not in {"pending", "in_progress", "completed"}:
            return f"invalid plan status: {status}"
        if status == "in_progress":
            in_progress_count += 1
        plan.append({"step": step, "status": status})
    if in_progress_count > 1:
        return "at most one plan item can be in_progress"

    explanation = str(tool_input.get("explanation") or "").strip()
    if len(explanation) > MAX_PLAN_EXPLANATION_CHARS:
        return f"explanation must be {MAX_PLAN_EXPLANATION_CHARS} characters or fewer"
    return {
        "goal_id": goal_id,
        "explanation": explanation or None,
        "plan": plan,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


__all__ = ["build_plan_state"]
