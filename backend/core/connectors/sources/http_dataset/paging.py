"""Multi-request planning for ``http_dataset``: pagination and parameter sweeps.

A single HTTP request can only ever reach the first page of a paged API. That
made the connector quietly under-fetch: it reported success having read page 1
of N, and nothing downstream could tell the difference between "that is all the
data" and "that is 1% of the data". This module turns one connector config into
the full sequence of requests needed to read the whole result set.

Two orthogonal mechanisms compose here:

*Pagination* walks one query to its end -- by page number, by row offset, or by
following a cursor the response hands back.

*Parameter sweeps* run the same paginated walk once per value of some request
parameter (each fiscal year, each keyword), because many public APIs cap what a
single query can return and expect callers to partition the question instead.

Every bound in here fails loudly. A page cap reached while the API still says
there is more raises rather than returning a short table, because a silently
truncated dataset is indistinguishable from a complete one at every later step.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from itertools import product
from typing import Any, Iterator, Literal, Optional, Sequence

PAGINATION_MODES = ("page_number", "offset", "cursor")
PARAM_LOCATIONS = ("query", "body_json")

# A sweep multiplies requests, and pagination multiplies them again. These caps
# exist so a typo (`values` holding 10,000 entries) fails at config time rather
# than after four hours of live requests.
MAX_PAGES_LIMIT = 10_000
MAX_SWEEP_COMBINATIONS = 1_000


class PagingConfigError(ValueError):
    """Raised for a pagination/sweep config that cannot describe real requests."""


def _dotted_get(payload: Any, path: str) -> Any:
    """Read ``a.b.c`` out of nested dicts, returning None if any hop is absent.

    List indices are deliberately unsupported: response envelopes address their
    paging metadata by name, and silently accepting ``items.0.next`` would mean
    a typo resolves to something plausible instead of failing.
    """
    current = payload
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _dotted_set(payload: dict[str, Any], path: str, value: Any) -> None:
    """Write ``a.b.c`` into nested dicts, creating intermediate objects.

    Overwrites a non-dict intermediate rather than raising: the caller has
    declared this path is where the parameter goes, and a stale scalar sitting
    at ``filters`` should not defeat that.
    """
    parts = path.split(".")
    current: dict[str, Any] = payload
    for part in parts[:-1]:
        nxt = current.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            current[part] = nxt
        current = nxt
    current[parts[-1]] = value


@dataclass(frozen=True)
class SweepAxis:
    """One request parameter to iterate, and the values to iterate over."""

    param: str
    location: Literal["query", "body_json"]
    values: tuple[Any, ...]
    # Column name under which this axis's value is recorded on every row it
    # produced. Without it, rows from `keyword=artillery` and
    # `keyword=energetics` are indistinguishable once merged into one table.
    label: Optional[str] = None


@dataclass(frozen=True)
class PaginationPlan:
    """How to walk one query from its first page to its last."""

    mode: Literal["page_number", "offset", "cursor"]
    param: str
    location: Literal["query", "body_json"]
    max_pages: int
    start: int = 1
    page_size: Optional[int] = None
    page_size_param: Optional[str] = None
    next_cursor_path: Optional[str] = None
    has_more_path: Optional[str] = None


@dataclass
class RequestPlan:
    """The full set of requests one config describes."""

    pagination: Optional[PaginationPlan] = None
    sweeps: tuple[SweepAxis, ...] = ()
    max_total_requests: int = 1_000

    @property
    def is_multi_request(self) -> bool:
        return self.pagination is not None or bool(self.sweeps)

    def sweep_combinations(self) -> list[tuple[Any, ...]]:
        """Every combination of sweep values, in declaration order.

        No sweeps yields a single empty combination so callers can treat the
        sweep-less case as one pass without branching.
        """
        if not self.sweeps:
            return [()]
        combos = list(product(*(axis.values for axis in self.sweeps)))
        if len(combos) > MAX_SWEEP_COMBINATIONS:
            raise PagingConfigError(
                f"parameter_sweep describes {len(combos)} combinations, above the "
                f"limit of {MAX_SWEEP_COMBINATIONS}. Narrow the value lists or "
                "split this into separate connectors."
            )
        return combos

    def sweep_labels(self, combination: Sequence[Any]) -> dict[str, Any]:
        """Provenance columns for the rows one combination produced."""
        labels: dict[str, Any] = {}
        for axis, value in zip(self.sweeps, combination):
            if not axis.label:
                continue
            # Structured sweep values (a keyword list, a date range object) are
            # serialized: a column has to hold a scalar, and the JSON form
            # still identifies which query produced the row.
            labels[axis.label] = (
                value
                if isinstance(value, (str, int, float, bool))
                else json.dumps(value, sort_keys=True)
            )
        return labels


@dataclass
class PageRequest:
    """One concrete HTTP request: the query params and body to send."""

    query_params: dict[str, Any] = field(default_factory=dict)
    body: Any = None
    page_index: int = 0
    sweep_values: tuple[Any, ...] = ()


def _coerce_location(raw: Any, *, field_name: str) -> Literal["query", "body_json"]:
    value = str(raw or "query").strip()
    if value not in PARAM_LOCATIONS:
        raise PagingConfigError(
            f"{field_name} must be one of {', '.join(PARAM_LOCATIONS)}, got {value!r}"
        )
    return value  # type: ignore[return-value]


def parse_pagination(raw: Any) -> Optional[PaginationPlan]:
    """Build a :class:`PaginationPlan` from the ``pagination`` config block."""
    if raw in (None, "", {}):
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PagingConfigError(f"pagination is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise PagingConfigError("pagination must be a JSON object")

    mode = str(raw.get("mode") or "").strip()
    if mode not in PAGINATION_MODES:
        raise PagingConfigError(
            f"pagination.mode must be one of {', '.join(PAGINATION_MODES)}, got {mode!r}"
        )
    param = str(raw.get("param") or "").strip()
    if not param:
        raise PagingConfigError("pagination.param is required (the page/offset/cursor parameter)")

    max_pages = int(raw.get("max_pages", 100))
    if not 1 <= max_pages <= MAX_PAGES_LIMIT:
        raise PagingConfigError(f"pagination.max_pages must be between 1 and {MAX_PAGES_LIMIT}")

    page_size = raw.get("page_size")
    page_size_param = str(raw.get("page_size_param") or "").strip() or None
    if page_size is not None:
        page_size = int(page_size)
        if page_size < 1:
            raise PagingConfigError("pagination.page_size must be at least 1")
    if mode == "offset" and page_size is None:
        # Offset paging advances by the page size; without it there is no way
        # to compute the next offset, and guessing would skip or duplicate rows.
        raise PagingConfigError("pagination.page_size is required when mode is 'offset'")

    next_cursor_path = str(raw.get("next_cursor_path") or "").strip() or None
    if mode == "cursor" and not next_cursor_path:
        raise PagingConfigError(
            "pagination.next_cursor_path is required when mode is 'cursor' "
            "(where in the response the next cursor appears, e.g. 'meta.next')"
        )

    return PaginationPlan(
        mode=mode,  # type: ignore[arg-type]
        param=param,
        location=_coerce_location(raw.get("location"), field_name="pagination.location"),
        max_pages=max_pages,
        start=int(raw.get("start", 0 if mode == "offset" else 1)),
        page_size=page_size,
        page_size_param=page_size_param,
        next_cursor_path=next_cursor_path,
        has_more_path=str(raw.get("has_more_path") or "").strip() or None,
    )


def parse_sweeps(raw: Any) -> tuple[SweepAxis, ...]:
    """Build sweep axes from the ``parameter_sweep`` config block."""
    if raw in (None, "", [], {}):
        return ()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PagingConfigError(f"parameter_sweep is not valid JSON: {exc}") from exc
    if not isinstance(raw, list):
        raise PagingConfigError("parameter_sweep must be a JSON array of axes")

    axes: list[SweepAxis] = []
    seen: set[tuple[str, str]] = set()
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise PagingConfigError(f"parameter_sweep[{index}] must be an object")
        param = str(entry.get("param") or "").strip()
        if not param:
            raise PagingConfigError(f"parameter_sweep[{index}].param is required")
        values = entry.get("values")
        if not isinstance(values, list) or not values:
            raise PagingConfigError(
                f"parameter_sweep[{index}].values must be a non-empty array"
            )
        location = _coerce_location(
            entry.get("location"), field_name=f"parameter_sweep[{index}].location"
        )
        key = (param, location)
        if key in seen:
            raise PagingConfigError(
                f"parameter_sweep declares {param!r} twice for the same location; "
                "one axis per parameter."
            )
        seen.add(key)
        label = entry.get("label")
        axes.append(
            SweepAxis(
                param=param,
                location=location,
                values=tuple(values),
                label=str(label).strip() if isinstance(label, str) and label.strip() else None,
            )
        )
    return tuple(axes)


def build_request(
    plan: RequestPlan,
    *,
    base_body: Any,
    combination: Sequence[Any],
    page_index: int,
    cursor: Any,
) -> PageRequest:
    """Produce the query params and body for one page of one sweep combination.

    ``base_body`` is deep-copied per request: sweep and page parameters are
    written into nested paths, and mutating the shared config body would leak
    one request's values into the next.
    """
    query_params: dict[str, Any] = {}
    body = copy.deepcopy(base_body) if isinstance(base_body, (dict, list)) else base_body

    def _place(param: str, location: str, value: Any) -> None:
        if location == "query":
            query_params[param] = value
            return
        nonlocal body
        if not isinstance(body, dict):
            raise PagingConfigError(
                f"{param!r} targets body_json, but request_body is not a JSON object"
            )
        _dotted_set(body, param, value)

    for axis, value in zip(plan.sweeps, combination):
        _place(axis.param, axis.location, value)

    pagination = plan.pagination
    if pagination is not None:
        if pagination.mode == "cursor":
            # The first request carries no cursor: sending an empty one is how
            # you get an API to reject the opening call of every sync.
            if cursor is not None:
                _place(pagination.param, pagination.location, cursor)
        elif pagination.mode == "offset":
            size = pagination.page_size or 0
            _place(pagination.param, pagination.location, pagination.start + page_index * size)
        else:
            _place(pagination.param, pagination.location, pagination.start + page_index)
        if pagination.page_size_param and pagination.page_size is not None:
            _place(pagination.page_size_param, pagination.location, pagination.page_size)

    return PageRequest(
        query_params=query_params,
        body=body,
        page_index=page_index,
        sweep_values=tuple(combination),
    )


def next_cursor(plan: PaginationPlan, payload: Any) -> Any:
    """The cursor for the following page, or None when the walk is done."""
    if plan.next_cursor_path is None:
        return None
    value = _dotted_get(payload, plan.next_cursor_path)
    return value if value not in (None, "", []) else None


def has_more(plan: PaginationPlan, payload: Any) -> Optional[bool]:
    """The API's own "is there another page" answer, if it publishes one.

    Returns None when the config names no such field, which means the caller
    must fall back to the weaker signals (a cursor, or an empty page).
    """
    if plan.has_more_path is None:
        return None
    value = _dotted_get(payload, plan.has_more_path)
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes"}
    if isinstance(value, (int, float)):
        return bool(value)
    return None


def page_cap_exceeded_message(plan: PaginationPlan, *, combination_label: str) -> str:
    return (
        f"pagination stopped at max_pages={plan.max_pages} for {combination_label} "
        "while the API still reported more results. The dataset would be "
        "silently incomplete, so the sync failed instead. Raise "
        "pagination.max_pages, or narrow the query with parameter_sweep."
    )


def iter_page_indices(plan: PaginationPlan) -> Iterator[int]:
    """Page indices 0..max_pages-1. Exhausting it means the cap was hit."""
    return iter(range(plan.max_pages))
