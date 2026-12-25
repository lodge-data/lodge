"""Wire parsing for typed ontology property filters."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import unquote

_SINGLE_VALUE_OPS = frozenset({"eq", "neq", "contains", "not_contains", "gt", "gte", "lt", "lte"})
NEGATED_PROPERTY_FILTER_OPS = {
    "not_exists": "exists",
    "not_contains": "contains",
    "not_in": "in",
}
VALID_PROPERTY_FILTER_OPS = frozenset(
    {*_SINGLE_VALUE_OPS, "in", "not_in", "between", "exists", "not_exists"}
)
MAX_PROPERTY_FILTERS = 32


@dataclass(frozen=True)
class PropertyFilter:
    key: str
    op: str
    values: list[str]


def parse_property_filters(raw: list[str]) -> list[PropertyFilter]:
    """Parse repeated ``prop`` query params; raise ValueError on bad input."""

    if len(raw) > MAX_PROPERTY_FILTERS:
        raise ValueError(f"Too many property filters: {len(raw)} (maximum {MAX_PROPERTY_FILTERS})")
    filters: list[PropertyFilter] = []
    for item in raw:
        parts = item.split(":", 2)
        if len(parts) < 2 or not parts[0]:
            raise ValueError(f"Invalid property filter {item!r}: expected 'key:op[:value]'")
        key = unquote(parts[0])
        op = parts[1]
        if op not in VALID_PROPERTY_FILTER_OPS:
            raise ValueError(
                f"Invalid property filter op {op!r} in {item!r}; "
                f"expected one of {sorted(VALID_PROPERTY_FILTER_OPS)}"
            )
        rest = parts[2] if len(parts) == 3 else None
        if op in ("exists", "not_exists"):
            if rest not in (None, ""):
                raise ValueError(f"Property filter {item!r}: {op!r} takes no value")
            values: list[str] = []
        elif rest is None or rest == "":
            raise ValueError(f"Property filter {item!r}: op {op!r} requires a value")
        elif op == "between":
            bounds = rest.split(":")
            if len(bounds) != 2 or not bounds[0] or not bounds[1]:
                raise ValueError(
                    f"Property filter {item!r}: 'between' requires exactly two "
                    "values as 'key:between:low:high'"
                )
            values = [unquote(bound) for bound in bounds]
        elif op in ("in", "not_in"):
            values = [unquote(member) for member in rest.split(",") if member]
            if not values:
                raise ValueError(f"Property filter {item!r}: 'in' requires at least one value")
        else:
            values = [unquote(rest)]
        filters.append(PropertyFilter(key=key, op=op, values=values))
    return filters


__all__ = [
    "MAX_PROPERTY_FILTERS",
    "NEGATED_PROPERTY_FILTER_OPS",
    "VALID_PROPERTY_FILTER_OPS",
    "PropertyFilter",
    "parse_property_filters",
]
