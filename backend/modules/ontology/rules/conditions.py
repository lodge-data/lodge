"""A rule's condition, checked against the one object it would fire for.

``{"property": <name>, "op": <op>, "value": <value>}``, or ``{}`` for none.
The operators are the ontology property filters' (``VALID_PROPERTY_FILTER_OPS``)
so an author who has written one knows the other. ``between`` and ``in`` take
a list value; ``exists`` / ``not_exists`` take none.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.modules.ontology.property_filter_parsing import VALID_PROPERTY_FILTER_OPS

_ORDERED = {"gt", "gte", "lt", "lte", "between"}


def validate_condition(condition: dict[str, Any]) -> None:
    """Raise ``ValueError`` for a condition the evaluator cannot honour."""
    if not condition:
        return
    extra = set(condition) - {"property", "op", "value"}
    if extra:
        raise ValueError(f"condition has unknown keys: {', '.join(sorted(extra))}")
    if not isinstance(condition.get("property"), str) or not condition["property"].strip():
        raise ValueError("condition.property is required")
    op = condition.get("op")
    if not isinstance(op, str) or op not in VALID_PROPERTY_FILTER_OPS:
        raise ValueError(
            f"condition.op must be one of {', '.join(sorted(VALID_PROPERTY_FILTER_OPS))}"
        )
    if op in {"exists", "not_exists"} and "value" in condition:
        raise ValueError(f"condition.op {op!r} does not take a value")
    if op not in {"exists", "not_exists"} and "value" not in condition:
        raise ValueError(f"condition.op {op!r} requires a value")
    value = condition.get("value")
    if op in {"in", "not_in"} and not isinstance(value, list):
        raise ValueError(f"condition.op {op!r} takes a list value")
    if op == "between":
        if not isinstance(value, list) or len(value) != 2:
            raise ValueError("condition.op 'between' takes a [low, high] value")
        bounds = value
    else:
        bounds = [value]
    kinds: list[type] = []
    if op in _ORDERED:
        for bound in bounds:
            if isinstance(bound, dict):
                if bound not in ({"relative": "today"}, {"relative": "now"}):
                    raise ValueError(
                        "ordered condition binding must be {'relative': 'today'} "
                        "or {'relative': 'now'}"
                    )
                kinds.append(date if bound["relative"] == "today" else datetime)
            else:
                parsed = _ordered_value(bound)
                if parsed is None:
                    raise ValueError(
                        "ordered condition value must be a number, ISO date, "
                        "or timezone-aware ISO datetime"
                    )
                kinds.append(type(parsed))
        if op == "between" and kinds[0] is not kinds[1]:
            raise ValueError("condition.op 'between' requires bounds of the same type")


def condition_holds(
    condition: dict[str, Any],
    properties: dict[str, Any],
    *,
    timezone_name: str = "UTC",
    now: datetime | None = None,
) -> bool:
    """Whether ``properties`` satisfy ``condition``. An empty one always holds.

    A condition that no longer validates, or a comparison the values cannot
    make, does not hold: a rule fires only when its author's test passes.
    """
    if not condition:
        return True
    try:
        validate_condition(condition)
    except ValueError:
        return False
    op = condition["op"]
    expected: Any = condition.get("value")
    actual: Any = properties.get(str(condition["property"]))
    present = actual not in (None, "")
    if op == "exists":
        return present
    if op == "not_exists":
        return not present
    if op in {"neq", "not_in", "not_contains"} and not present:
        return True
    if not present:
        return False
    try:
        if op == "eq":
            return _same(actual, expected)
        if op == "neq":
            return not _same(actual, expected)
        if op == "in":
            return any(_same(actual, item) for item in expected)
        if op == "not_in":
            return not any(_same(actual, item) for item in expected)
        if op == "contains":
            return str(expected).lower() in str(actual).lower()
        if op == "not_contains":
            return str(expected).lower() not in str(actual).lower()
        if op in _ORDERED:
            instant = now or datetime.now(timezone.utc)

            def resolve(value: Any) -> Any:
                if value == {"relative": "today"}:
                    return instant.astimezone(ZoneInfo(timezone_name)).date()
                if value == {"relative": "now"}:
                    return instant.astimezone(timezone.utc)
                return _ordered_value(value)

            actual_value = _ordered_value(actual)
            bounds = [resolve(v) for v in expected] if op == "between" else [resolve(expected)]
            if actual_value is None or any(
                v is None or type(v) is not type(actual_value) for v in bounds
            ):
                return False
            if op == "between":
                return bounds[0] <= actual_value <= bounds[1]
            bound = bounds[0]
            return {
                "gt": actual_value > bound,
                "gte": actual_value >= bound,
                "lt": actual_value < bound,
                "lte": actual_value <= bound,
            }[op]
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return False
    return False


def _ordered_value(value: Any) -> float | date | datetime | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
        return number if isfinite(number) else None
    except (TypeError, ValueError):
        pass
    if not isinstance(value, str):
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.utcoffset() is not None else None
    except ValueError:
        return None


def _same(actual: Any, expected: Any) -> bool:
    """Equality as a filter means it: numbers by value, text case-insensitively."""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return str(actual).lower() == str(expected).lower()
    try:
        return float(actual) == float(expected)
    except (TypeError, ValueError):
        return str(actual).strip().lower() == str(expected).strip().lower()


__all__ = ["condition_holds", "validate_condition"]
