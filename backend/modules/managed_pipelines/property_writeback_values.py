"""Read a pipeline row's cell and turn it into the property value to store."""

from __future__ import annotations

import json
from typing import Any

from backend.models.knowledge.entity_type_definitions import PROPERTY_TYPE_NUMBER


def stores_same_value(properties: dict[str, Any], name: str, value: Any) -> bool:
    """Whether storing ``value`` as ``properties[name]`` would change nothing.

    Compared as the JSON value readers see, not with Python ``==``: numbers
    compare by value (``12`` and ``12.0`` are one JSON number), but a boolean
    never equals a number and text never equals a number, so ``True`` over
    ``1`` or ``"12"`` over ``12`` is a change. A missing property or a stored
    ``null`` always differs from a present value.
    """

    if name not in properties:
        return False
    current = properties[name]
    if isinstance(current, bool) or isinstance(value, bool):
        return isinstance(current, bool) and isinstance(value, bool) and current == value
    if isinstance(current, (int, float)) and isinstance(value, (int, float)):
        return current == value
    return type(current) is type(value) and current == value


def cell(row: dict[str, Any], field: str) -> Any:
    """``row[field]``, or the value at a dotted path into nested objects.

    An ontology query emits each entity's properties nested under
    ``properties``, so ``properties.risk_score`` names one of them without a
    flattening step in between. A literal key wins over a path, so a column
    that happens to contain a dot is still addressable.
    """

    if field in row:
        return row[field]
    current: Any = row
    for part in field.split("."):
        if isinstance(current, str):
            # A cell read back from a materialized table can hold a nested
            # object as its JSON text; a path into it means the object.
            current = _decoded_object(current)
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _decoded_object(text: str) -> Any:
    stripped = text.strip()
    if not stripped.startswith("{"):
        return None
    try:
        return json.loads(stripped)
    except ValueError:
        return None


def coerce_property_value(raw: Any, value_type: str) -> Any:
    """The JSON value to store for ``raw`` under a property of ``value_type``.

    Numbers are strict: a number property takes ints, floats, and numeric
    strings, and refuses anything else with a message the row carries
    downstream. Every other type stores scalars as they come; the typed
    row parser applies enum aliases and date parsing on its own.
    """

    if isinstance(raw, bool):
        if value_type == PROPERTY_TYPE_NUMBER:
            raise ValueError(f"{raw!r} is not a number")
        return raw
    if value_type == PROPERTY_TYPE_NUMBER:
        if isinstance(raw, (int, float)):
            return raw
        if isinstance(raw, str):
            try:
                return float(raw.strip())
            except ValueError:
                raise ValueError(f"{raw!r} is not a number") from None
        raise ValueError(f"{type(raw).__name__} is not a number")
    if isinstance(raw, (str, int, float)):
        return raw.strip() if isinstance(raw, str) else raw
    raise ValueError(f"{type(raw).__name__} values cannot be stored as a property")


def inferred_value_type(values: Any) -> str:
    """``number`` when every present value reads as one, else ``string``."""

    present = [value for value in values if value is not None and value != ""]
    if not present:
        return "string"
    for value in present:
        if isinstance(value, bool):
            return "string"
        if isinstance(value, (int, float)):
            continue
        if isinstance(value, str):
            try:
                float(value.strip())
            except ValueError:
                return "string"
            continue
        return "string"
    return PROPERTY_TYPE_NUMBER
