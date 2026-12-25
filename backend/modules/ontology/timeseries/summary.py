"""Group complete aligned ontology observations into numeric summaries."""

import json
import math
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.modules.ontology.timeseries.summary_transition_models import SummaryTransitions


class HistorySummaryWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=64)
    start: datetime
    end: datetime


SummaryProjectionMeasure = Literal[
    "entity_count",
    "window_entity_count",
    "group_count",
    "observation_count",
    "group_change_count",
]


class HistorySummaryProjection(BaseModel):
    """Declarative bounded aggregates over a complete cohort projection."""

    model_config = ConfigDict(extra="forbid")
    measures: list[SummaryProjectionMeasure] = Field(default_factory=list, max_length=8)
    transitions: SummaryTransitions | None = None

    @model_validator(mode="after")
    def unique_measures(self) -> "HistorySummaryProjection":
        if not self.measures and self.transitions is None:
            raise ValueError("A summary projection requires measures or transitions.")
        if len(self.measures) != len(set(self.measures)):
            raise ValueError("Summary projection measures must be unique.")
        return self

    def shape_key(self) -> dict[str, Any]:
        """The part of the projection that identifies its materialized shape.

        A measures-only projection keys exactly as it always has, so shapes
        built before transitions existed keep their identity.
        """

        key: dict[str, Any] = {"measures": list(self.measures)}
        if self.transitions is not None:
            key["transitions"] = self.transitions.shape_key()
        return key


class HistorySummaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: datetime
    end: datetime
    group_by: list[str] = Field(default_factory=list, max_length=4)
    anchor_property: str = Field(min_length=1, max_length=128)
    timestamp_mode: Literal["all", "bounds", "none"] = "all"
    include_source_refs: bool = True
    wire_format: Literal["objects", "compact", "columnar"] = "objects"
    value_fields: (
        list[
            Literal[
                "count",
                "numeric_count",
                "sum",
                "mean",
                "min",
                "max",
                "first",
                "last",
                "source_ref_ids",
            ]
        ]
        | None
    ) = Field(default=None, min_length=1, max_length=9)
    windows: list[HistorySummaryWindow] = Field(default_factory=list, max_length=32)
    projection: HistorySummaryProjection | None = None

    @model_validator(mode="after")
    def unique_window_keys(self) -> "HistorySummaryRequest":
        keys = [window.key for window in self.windows]
        if len(keys) != len(set(keys)):
            raise ValueError("Summary window keys must be unique.")
        if self.transitions is not None:
            _validate_transitions(self, self.transitions)
        return self

    @property
    def transitions(self) -> SummaryTransitions | None:
        """The requested transitions projection, if any."""

        return self.projection.transitions if self.projection else None


def _validate_transitions(request: HistorySummaryRequest, transitions: SummaryTransitions) -> None:
    """Cross-field rules a transitions projection needs from its summary request."""

    if len(request.windows) < 2:
        raise ValueError("Transitions compare consecutive windows; request at least two.")
    starts = [_utc(window.start) for window in request.windows]
    if starts != sorted(starts):
        raise ValueError("Transition windows must be listed in ascending start order.")
    if transitions.dimension not in request.group_by:
        raise ValueError("The transition dimension must be one of group_by.")
    if transitions.sequence is None and request.timestamp_mode == "none":
        raise ValueError(
            "Transitions without a sequence order memberships by observation time; "
            "use timestamp_mode bounds or all, or name sequence properties."
        )
    needed = {"last"} | ({"first"} if transitions.sequence is not None else set())
    if request.value_fields is not None and not needed.issubset(request.value_fields):
        raise ValueError(
            "Transitions read each membership's "
            + " and ".join(sorted(needed))
            + " values; include them in value_fields or omit value_fields."
        )


def summarize_histories(
    histories: dict[str, list[dict[str, Any]]], request: HistorySummaryRequest
) -> list[dict[str, Any]]:
    """Summarize only timestamps with an anchor observation, without imputation.

    All inputs must already have passed property visibility. Missing dimensions
    suppress the result so their values cannot leak through counts or groups.
    Numeric aggregates carry their own denominator; nulls never become zero.
    """
    # Policy masks replace a history with a scalar marker. Never aggregate that
    # marker or let a masked grouping dimension expose its observation count.
    histories = {name: points for name, points in histories.items() if isinstance(points, list)}
    if any(name not in histories for name in [request.anchor_property, *request.group_by]):
        return []
    aligned: dict[datetime, dict[str, Any]] = defaultdict(dict)
    sources: dict[tuple[datetime, str], set[str]] = defaultdict(set)
    start, end = _utc(request.start), _utc(request.end)
    requested_windows = [
        (window.key, _utc(window.start), _utc(window.end)) for window in request.windows
    ]
    for name, points in histories.items():
        for point in points:
            timestamp = _utc(point["timestamp"])
            if start <= timestamp <= end:
                value = point.get("value")
                if isinstance(value, float) and not math.isfinite(value):
                    value = None
                aligned[timestamp].setdefault(name, value)
                if point.get("source_ref_id"):
                    sources[timestamp, name].add(str(point["source_ref_id"]))
    groups: dict[tuple[str | None, tuple[str, ...]], list[tuple[datetime, dict[str, Any]]]] = (
        defaultdict(list)
    )
    for timestamp, row in sorted(aligned.items()):
        if row.get(request.anchor_property) is None:
            continue
        group_key = tuple(
            json.dumps(row.get(name), sort_keys=True, allow_nan=False) for name in request.group_by
        )
        window_keys: list[str | None] = [
            key
            for key, window_start, window_end in requested_windows
            if window_start <= timestamp <= window_end
        ] or ([None] if not requested_windows else [])
        for window_key in window_keys:
            groups[window_key, group_key].append((timestamp, row))
    result = []
    for (window_key, group_values), rows in groups.items():
        values = {}
        for name in histories:
            observed = [
                (timestamp, row[name]) for timestamp, row in rows if row.get(name) is not None
            ]
            numbers = [
                float(value)
                for _, value in observed
                if isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
            ]
            try:
                total = math.fsum(numbers) if numbers else None
            except OverflowError as exc:
                raise ValueError(
                    f"Numeric summary for {name} exceeds the finite number range."
                ) from exc
            values[name] = {
                "count": len(observed),
                "numeric_count": len(numbers),
                "sum": total,
                "mean": total / len(numbers) if total is not None else None,
                "min": min(numbers) if numbers else None,
                "max": max(numbers) if numbers else None,
                "first": observed[0][1] if observed else None,
                "last": observed[-1][1] if observed else None,
                "source_ref_ids": (
                    sorted(
                        {source for timestamp, _ in observed for source in sources[timestamp, name]}
                    )
                    if request.include_source_refs
                    else []
                ),
            }
        result.append(
            {
                **({"window": window_key} if window_key is not None else {}),
                "group": dict(
                    zip(
                        request.group_by,
                        (json.loads(value) for value in group_values),
                        strict=True,
                    )
                ),
                "observation_count": len(rows),
                "timestamps": _summary_timestamps(rows, request.timestamp_mode),
                "values": values,
            }
        )
    return result


def _summary_timestamps(
    rows: list[tuple[datetime, dict[str, Any]]], mode: Literal["all", "bounds", "none"]
) -> list[str]:
    if mode == "none" or not rows:
        return []
    if mode == "bounds":
        bounds = [rows[0][0]]
        if rows[-1][0] != rows[0][0]:
            bounds.append(rows[-1][0])
        return [timestamp.isoformat() for timestamp in bounds]
    return [timestamp.isoformat() for timestamp, _ in rows]


def _utc(value: datetime | str) -> datetime:
    parsed = (
        datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    )
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
