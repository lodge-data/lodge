"""Request contract of the transitions projection over a cohort summary.

A transition compares where each entity was, along one group-by dimension, in
consecutive requested windows: which entities moved to another group, which
stayed, and which appear in only one of the two windows. The request names the
dimension, the per-window values to carry on each returned row, and the
grouping of the counts; it never names a domain.

Only ``dimension``, ``sequence`` and ``values`` decide what the materialized
index retains (see ``shape_key``). ``order_by``, ``count_by``, ``rows``,
``limit`` and ``cursor`` are applied when a read renders the index, so every
page, ordering and count grouping of one shape is served from the same build.
"""

from __future__ import annotations

import math
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_TRANSITION_VALUES = 16
MAX_TRANSITION_COUNT_BY = 8
MAX_TRANSITION_BINS = 32
MAX_TRANSITION_ROWS_PER_PAGE = 25_000
DEFAULT_TRANSITION_ROWS_PER_PAGE = 10_000
#: A count grouping that produces more distinct tuples than this is refused:
#: past it the counts are per-entity rows in disguise and should be binned.
MAX_TRANSITION_COUNT_TUPLES = 50_000

_CURSOR = re.compile(r"^(\d{1,3})\.(\d{1,3})\.([0-9a-f-]{36})\.(\d{1,6})$")


class TransitionBin(BaseModel):
    """One labelled numeric interval; a value lands in the first bin that contains it.

    A bin without bounds contains every numeric value. Non-numeric and missing
    values land in no bin and are counted under a null key.
    """

    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=64)
    gt: float | None = None
    gte: float | None = None
    lt: float | None = None
    lte: float | None = None

    @model_validator(mode="after")
    def coherent_bounds(self) -> "TransitionBin":
        bounds = [value for value in (self.gt, self.gte, self.lt, self.lte) if value is not None]
        if any(not math.isfinite(value) for value in bounds):
            raise ValueError("Transition bin bounds must be finite numbers.")
        if self.gt is not None and self.gte is not None:
            raise ValueError("A transition bin takes gt or gte, not both.")
        if self.lt is not None and self.lte is not None:
            raise ValueError("A transition bin takes lt or lte, not both.")
        lower = self.gt if self.gt is not None else self.gte
        upper = self.lt if self.lt is not None else self.lte
        if lower is not None and upper is not None:
            closed = self.gte is not None and self.lte is not None
            if lower > upper or (lower == upper and not closed):
                raise ValueError(f"Transition bin {self.key!r} contains no value.")
        return self

    def contains(self, value: float) -> bool:
        return (
            (self.gt is None or value > self.gt)
            and (self.gte is None or value >= self.gte)
            and (self.lt is None or value < self.lt)
            and (self.lte is None or value <= self.lte)
        )


class TransitionCountBy(BaseModel):
    """One dimension of a count tuple, evaluated on an entity's membership.

    ``field`` is the transition dimension or one of the carried ``values``.
    Without ``bins`` the raw value is the key. With ``bins`` the key is the
    label of the first containing bin. ``change`` compares the membership's
    value with the entity's last membership in the preceding requested window
    (value minus that earlier value) and requires ``bins``.
    """

    model_config = ConfigDict(extra="forbid")
    field: str = Field(min_length=1, max_length=128)
    bins: list[TransitionBin] | None = Field(
        default=None, min_length=1, max_length=MAX_TRANSITION_BINS
    )
    change: bool = False

    @model_validator(mode="after")
    def coherent(self) -> "TransitionCountBy":
        if self.change and self.bins is None:
            raise ValueError("A change count dimension requires bins.")
        if self.bins is not None:
            keys = [item.key for item in self.bins]
            if len(keys) != len(set(keys)):
                raise ValueError(f"Bin keys of {self.field!r} must be unique.")
        return self

    def label(self) -> str:
        return f"{self.field}:change" if self.change else self.field


class TransitionSequence(BaseModel):
    """Properties that order an entity's memberships within a window.

    ``start`` and ``end`` bound each membership (the first observed ``start``
    value and the last observed ``end`` value). A move is sequenced only when the
    earlier membership's end is strictly before the later one's start.
    """

    model_config = ConfigDict(extra="forbid")
    start: str = Field(min_length=1, max_length=128)
    end: str = Field(min_length=1, max_length=128)


class SummaryTransitions(BaseModel):
    """Entities whose group along ``dimension`` changed between consecutive windows."""

    model_config = ConfigDict(extra="forbid")
    dimension: str = Field(min_length=1, max_length=128)
    sequence: TransitionSequence | None = None
    values: list[str] = Field(default_factory=list, max_length=MAX_TRANSITION_VALUES)
    count_by: list[TransitionCountBy] = Field(
        default_factory=list, max_length=MAX_TRANSITION_COUNT_BY
    )
    order_by: Literal["start", "end"] = "start"
    rows: Literal["none", "moves", "all"] = "moves"
    limit: int = Field(
        default=DEFAULT_TRANSITION_ROWS_PER_PAGE, ge=1, le=MAX_TRANSITION_ROWS_PER_PAGE
    )
    cursor: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def coherent(self) -> "SummaryTransitions":
        if len(self.values) != len(set(self.values)):
            raise ValueError("Transition values must be unique.")
        countable = {self.dimension, *self.values}
        unknown = sorted({item.field for item in self.count_by} - countable)
        if unknown:
            raise ValueError(
                "Transition count_by fields must be the dimension or a carried value: "
                + ", ".join(unknown)
            )
        labels = [item.label() for item in self.count_by]
        if len(labels) != len(set(labels)):
            raise ValueError("Transition count_by dimensions must be unique.")
        if self.cursor is not None:
            parse_transition_cursor(self.cursor)
        return self

    def read_properties(self) -> set[str]:
        """Every property a transition reads; each must be readable for an entity to count."""

        names = {self.dimension, *self.values}
        if self.sequence is not None:
            names.update((self.sequence.start, self.sequence.end))
        return names

    def shape_key(self) -> dict[str, Any]:
        """What the materialized index retains; render-time options are excluded."""

        return {
            "dimension": self.dimension,
            "sequence": self.sequence.model_dump(mode="json") if self.sequence else None,
            "values": list(self.values),
        }


def parse_transition_cursor(cursor: str) -> tuple[int, int, str, int]:
    """``to_window.from_window.entity_id.position``, as returned in ``next_cursor``."""

    match = _CURSOR.match(cursor)
    if match is None:
        raise ValueError("Transition cursor is malformed; pass next_cursor unchanged.")
    to_window, from_window, entity_id, position = match.groups()
    return int(to_window), int(from_window), entity_id, int(position)


__all__ = [
    "DEFAULT_TRANSITION_ROWS_PER_PAGE",
    "MAX_TRANSITION_COUNT_TUPLES",
    "MAX_TRANSITION_ROWS_PER_PAGE",
    "SummaryTransitions",
    "TransitionBin",
    "TransitionCountBy",
    "TransitionSequence",
    "parse_transition_cursor",
]
