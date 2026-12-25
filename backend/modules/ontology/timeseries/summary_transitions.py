"""Transitions between consecutive windows of a materialized cohort projection.

Membership.  Each summary row of an entity in one window is one membership:
its group value along the transition dimension, its sequence bounds, and the
carried values (a group-by property's group value, otherwise the property's
last observed value in that membership).

Order and tie-breaking.  Within a window an entity's memberships are ordered by
start, then end, then the dimension value's JSON text (``order_by="start"``,
the default), or by end, then start, then the dimension value
(``order_by="end"``). A missing bound (null or an empty string) sorts first;
numbers sort before strings; strings compare by code point. Without
``sequence`` the bounds are the membership's first and last observation
timestamps. For the pair of windows N-1 and N the entity's *from* membership is
its last membership in N-1 and its *to* membership is its first in N, so an
entity that held several groups in one window is compared by where it ended
that window and where it began the next. With ``order_by="end"`` the from
membership is the one that ended last, which is the natural choice for "the
value an entity finished the window with".

Outcomes per pair.  An entity in both windows ``moved`` (different group),
``stayed`` (same group), or is ``unsequenced`` when the from membership's end
is missing, not comparable with, or not strictly before the to membership's
start; an unsequenced pair is neither a move nor a stay. An entity only in N-1
``departed``; only in N, ``arrived``. Consecutive memberships inside one window
with different groups and sequenced bounds are within-window moves.

``prior`` values on a row are the entity's last membership in the window
before the row's from window, when that window was requested.
"""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from backend.modules.ontology.timeseries.summary import HistorySummaryRequest, _utc
from backend.modules.ontology.timeseries.summary_transition_models import (
    MAX_TRANSITION_COUNT_TUPLES,
    SummaryTransitions,
    TransitionCountBy,
    parse_transition_cursor,
)

ROW_COLUMNS = (
    "entity_id",
    "name",
    "from_window",
    "to_window",
    "outcome",
    "from_group",
    "to_group",
    "from_values",
    "to_values",
    "prior_values",
)
COUNT_COLUMNS = ("present", "moved", "stayed", "departed", "unsequenced")

# Index member layout: [dimension value, start, end, carried values].
_DIM, _START, _END, _VALUES = range(4)


def transition_members(row: dict[str, Any], transitions: SummaryTransitions) -> list[Any] | None:
    """One summary row as an index member, or ``None`` when it lacks the dimension."""

    group = row.get("group")
    if not isinstance(group, dict) or transitions.dimension not in group:
        return None
    raw_values = row.get("values")
    values: dict[str, Any] = raw_values if isinstance(raw_values, dict) else {}

    def stat(name: str, field: str) -> Any:
        if name in group:
            return group[name]
        stats = values.get(name)
        return stats.get(field) if isinstance(stats, dict) else None

    if transitions.sequence is not None:
        start = stat(transitions.sequence.start, "first")
        end = stat(transitions.sequence.end, "last")
    else:
        stamps = [_iso(value) for value in row.get("timestamps") or []]
        start, end = (stamps[0], stamps[-1]) if stamps else (None, None)
    return [
        group[transitions.dimension],
        start,
        end,
        [stat(name, "last") for name in transitions.values],
    ]


def order_members(members: list[list[Any]], order_by: str = "start") -> list[list[Any]]:
    first, second = (_START, _END) if order_by == "start" else (_END, _START)
    return sorted(
        members,
        key=lambda item: (_order(item[first]), _order(item[second]), _json(item[_DIM])),
    )


def render_summary_transitions(
    index: dict[str, Any],
    request: HistorySummaryRequest,
    readable: dict[uuid.UUID, str],
    *,
    row_entities: set[str] | None = None,
) -> dict[str, Any]:
    """Render pair outcomes, counts and one page of rows for readable entities.

    ``readable`` maps each entity the caller may count to its display name;
    every other owner is absent from the result, never reported as hidden.
    ``row_entities`` (entity id strings), when given, limits rows to entities
    the caller may read as records; counts still cover every readable entity.
    Raises ``ValueError`` (a 4xx) when the index lacks transition members or a
    count grouping exceeds its bound.
    """

    transitions = request.transitions
    assert transitions is not None
    owners = index.get("owners")
    if not isinstance(owners, dict):
        raise ValueError("Malformed summary projection index.")
    windows = [window.key for window in request.windows]
    count_key = _count_key(transitions)
    pairs: list[dict[str, Any]] = [
        {"from": windows[i - 1], "to": windows[i], **dict.fromkeys(_PAIR_OUTCOMES, 0)}
        for i in range(1, len(windows))
    ]
    within: list[dict[str, Any]] = [{"window": key, "moved": 0} for key in windows]
    counts: dict[tuple[int, str], list[Any]] = {}
    memberships: dict[tuple[int, str], list[Any]] = {}
    # Row sort key, then what a row is built from; only the returned page is built.
    rows: list[tuple[tuple[int, int, str, int], tuple[Any, ...]]] = []

    for owner_id, name in readable.items():
        entity = str(owner_id)
        owner = owners.get(entity)
        if not isinstance(owner, dict):
            continue
        per_window = [_window_members(owner, key, transitions.order_by) for key in windows]
        lasts = [members[-1] if members else None for members in per_window]
        seen: set[tuple[int, str]] = set()
        emit = transitions.rows != "none" and (row_entities is None or entity in row_entities)
        for wi, members in enumerate(per_window):
            previous = lasts[wi - 1] if wi else None
            for member in members:
                key = count_key(member, previous)
                slot_key = (wi, _json(key))
                slot = memberships.setdefault(slot_key, [wi, key, 0, 0])
                slot[2] += 1
                if slot_key not in seen:
                    seen.add(slot_key)
                    slot[3] += 1
            for position in range(1, len(members)):
                before, after = members[position - 1], members[position]
                if _same(before, after) or not _sequenced(before, after):
                    continue
                within[wi]["moved"] += 1
                if emit:
                    rows.append(
                        (
                            (wi, wi, entity, position),
                            (entity, name, wi, wi, "moved", before, after, previous),
                        )
                    )
        for wi in range(1, len(windows)):
            previous_last = lasts[wi - 1]
            first_after = per_window[wi][0] if per_window[wi] else None
            pair = pairs[wi - 1]
            if previous_last is None:
                if first_after is not None:
                    pair["arrived"] += 1
                continue
            prior = lasts[wi - 2] if wi > 1 else None
            if first_after is None:
                outcome = "departed"
            elif not _sequenced(previous_last, first_after):
                outcome = "unsequenced"
            else:
                outcome = "stayed" if _same(previous_last, first_after) else "moved"
            pair[outcome] += 1
            key = count_key(previous_last, prior)
            slot = counts.setdefault((wi - 1, _json(key)), [wi - 1, key, 0, 0, 0, 0, 0])
            slot[2] += 1
            slot[2 + COUNT_COLUMNS.index(outcome)] += 1
            if (
                emit
                and first_after is not None
                and (transitions.rows == "all" or outcome == "moved")
            ):
                rows.append(
                    (
                        (wi, wi - 1, entity, 0),
                        (entity, name, wi - 1, wi, outcome, previous_last, first_after, prior),
                    )
                )

    for label, table in (("count", counts), ("membership count", memberships)):
        if len(table) > MAX_TRANSITION_COUNT_TUPLES:
            raise ValueError(
                f"Transition {label} grouping produces {len(table)} distinct tuples, above "
                f"the {MAX_TRANSITION_COUNT_TUPLES} limit; bin continuous values or group by "
                "fewer fields."
            )
    page, next_cursor = _page(rows, transitions)
    return {
        "dimension": transitions.dimension,
        "windows": windows,
        "values": list(transitions.values),
        "pairs": pairs,
        "within": within,
        "count_by": [item.label() for item in transitions.count_by],
        "count_columns": list(COUNT_COLUMNS),
        "counts": [counts[key] for key in sorted(counts)],
        "membership_counts": [memberships[key] for key in sorted(memberships)],
        "row_columns": list(ROW_COLUMNS),
        "rows": page,
        "row_count": len(rows),
        "has_more": next_cursor is not None,
        "next_cursor": next_cursor,
    }


_PAIR_OUTCOMES = ("moved", "stayed", "unsequenced", "departed", "arrived")


def _window_members(owner: dict[str, Any], window: str, order_by: str) -> list[list[Any]]:
    value = owner.get(window)
    if not isinstance(value, dict):
        return []
    members = value.get("members")
    if not isinstance(members, list):
        raise ValueError("Malformed summary projection index: transition members are missing.")
    # The index stores members in start order; only another order needs a sort.
    return members if order_by == "start" else order_members(members, order_by)


def _row(
    entity: str,
    name: str,
    from_window: int,
    to_window: int,
    outcome: str,
    before: list[Any],
    after: list[Any],
    prior: list[Any] | None,
) -> list[Any]:
    return [
        entity,
        name,
        from_window,
        to_window,
        outcome,
        before[_DIM],
        after[_DIM],
        before[_VALUES],
        after[_VALUES],
        prior[_VALUES] if prior is not None else None,
    ]


def _page(
    rows: list[tuple[tuple[int, int, str, int], tuple[Any, ...]]],
    transitions: SummaryTransitions,
) -> tuple[list[list[Any]], str | None]:
    rows.sort(key=lambda item: item[0])
    if transitions.cursor is not None:
        after = parse_transition_cursor(transitions.cursor)
        rows = [item for item in rows if item[0] > after]
    page = [_row(*parts) for _, parts in rows[: transitions.limit]]
    if len(rows) <= transitions.limit:
        return page, None
    to_window, from_window, entity, position = rows[transitions.limit - 1][0]
    return page, f"{to_window}.{from_window}.{entity}.{position}"


def _count_key(
    transitions: SummaryTransitions,
) -> Callable[[list[Any], list[Any] | None], list[Any]]:
    """The count tuple of a membership, given the entity's last membership one window earlier."""

    positions = {name: index for index, name in enumerate(transitions.values)}

    def value(field: str, member: list[Any]) -> Any:
        return member[_DIM] if field == transitions.dimension else member[_VALUES][positions[field]]

    def key(item: TransitionCountBy, member: list[Any], previous: list[Any] | None) -> Any:
        current = value(item.field, member)
        if item.change:
            before = value(item.field, previous) if previous is not None else None
            current = current - before if _number(current) and _number(before) else None
        if item.bins is None:
            return current
        if not _number(current):
            return None
        return next((bin_.key for bin_ in item.bins if bin_.contains(float(current))), None)

    return lambda member, previous: [key(item, member, previous) for item in transitions.count_by]


def _number(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # an integer beyond the float range is not comparable as a number
        return False


def _missing(value: Any) -> bool:
    return value is None or value == ""


def _order(value: Any) -> tuple[Any, ...]:
    if _missing(value):
        return (0,)
    if _number(value):
        return (1, float(value))
    if isinstance(value, str):
        return (2, value)
    return (3, _json(value))


def _sequenced(before: list[Any], after: list[Any]) -> bool:
    end, start = before[_END], after[_START]
    if _missing(end) or _missing(start):
        return False
    if _number(end) and _number(start):
        return float(end) < float(start)
    if isinstance(end, str) and isinstance(start, str):
        return end < start
    return False


def _same(before: list[Any], after: list[Any]) -> bool:
    left, right = before[_DIM], after[_DIM]
    if type(left) is type(right) and isinstance(left, (str, int, float)):
        return left == right
    return _json(left) == _json(right)


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _iso(value: Any) -> str:
    return _utc(value if isinstance(value, datetime) else str(value)).isoformat(
        timespec="microseconds"
    )


__all__ = [
    "COUNT_COLUMNS",
    "ROW_COLUMNS",
    "order_members",
    "render_summary_transitions",
    "transition_members",
]
