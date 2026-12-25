"""Saved ZoomInfo search definitions, kept in the connection's config.

``searches`` is JSON text: a list of ``{"name", "type", "filters"}`` objects.
``type`` is ``contact`` or ``company``. ``filters`` holds ZoomInfo's own search
fields (for example ``jobTitle``, ``managementLevel``, ``companyName``,
``zipCode``), which ZoomInfo validates and reports on if it rejects one.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from backend.core.connectors.providers.zoominfo.client import SEARCH_KINDS

MAX_SEARCHES = 50
_FILTER_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]{0,63}")
# Lodge pages through results itself.
_RESERVED = {"rpp", "page"}


@dataclass(frozen=True)
class SearchDefinition:
    name: str
    kind: str
    filters: dict[str, Any]

    @property
    def stream(self) -> str:
        return "search_" + re.sub(r"[^a-z0-9]+", "_", self.name.lower()).strip("_")

    @property
    def label(self) -> str:
        return self.name


def parse_searches(raw: Any) -> list[SearchDefinition]:
    """Validate the configured searches, refusing anything ZoomInfo could not run."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Saved searches must be valid JSON ({exc.msg} at line {exc.lineno}, "
                f"column {exc.colno})."
            ) from exc
    if not isinstance(raw, list) or not raw:
        raise ValueError("Add at least one saved search.")
    if len(raw) > MAX_SEARCHES:
        raise ValueError(f"A connection can hold at most {MAX_SEARCHES} saved searches.")
    definitions = [_definition(item, index) for index, item in enumerate(raw, start=1)]
    streams: dict[str, str] = {}
    for definition in definitions:
        if not definition.stream[len("search_") :]:
            raise ValueError(f"Search {definition.name!r} needs a name with letters or numbers.")
        if definition.stream in streams:
            raise ValueError(
                f"Searches {streams[definition.stream]!r} and {definition.name!r} would "
                "fill the same table. Give each search a different name."
            )
        streams[definition.stream] = definition.name
    return definitions


def _definition(item: Any, index: int) -> SearchDefinition:
    where = f"Search {index}"
    if not isinstance(item, dict):
        raise ValueError(f"{where} must be an object with name, type, and filters.")
    unknown = sorted(set(item) - {"name", "type", "filters"})
    if unknown:
        raise ValueError(f"{where} has unknown fields: {', '.join(unknown)}.")
    name = item.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
        raise ValueError(f"{where} needs a name of 1 to 80 characters.")
    where = f"Search {name.strip()!r}"
    kind = item.get("type")
    if kind not in SEARCH_KINDS:
        raise ValueError(f"{where} needs type contact or company.")
    filters = item.get("filters")
    if not isinstance(filters, dict) or not filters:
        raise ValueError(f'{where} needs at least one filter, such as {{"jobTitle": "Director"}}.')
    for key, value in filters.items():
        if not _FILTER_NAME.fullmatch(str(key)) or key in _RESERVED:
            raise ValueError(f"{where} has a filter name ZoomInfo cannot use: {key!r}.")
        if not _filter_value(value):
            raise ValueError(
                f"{where} filter {key!r} must be text, a number, true or false, or a list of those."
            )
    return SearchDefinition(name=name.strip(), kind=kind, filters=dict(filters))


def _filter_value(value: Any) -> bool:
    if isinstance(value, (str, int, float, bool)):
        return True
    return (
        isinstance(value, list)
        and bool(value)
        and all(
            isinstance(item, (str, int, float)) and not isinstance(item, bool) for item in value
        )
    )
