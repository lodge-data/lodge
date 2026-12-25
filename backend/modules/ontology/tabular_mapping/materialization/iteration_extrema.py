"""Bounded first/min/max/last telemetry for repeated materialization stages."""

from __future__ import annotations

from typing import Generic, TypeVar

_TMeasure = TypeVar("_TMeasure", int, float)


class IterationExtrema(Generic[_TMeasure]):
    """Retain four fixed-size values per stage instead of every iteration."""

    def __init__(self) -> None:
        self._values: dict[str, tuple[_TMeasure, _TMeasure, _TMeasure, _TMeasure]] = {}

    def record(
        self,
        stage: str,
        values: tuple[_TMeasure, _TMeasure, _TMeasure, _TMeasure],
        *,
        accumulate: bool,
    ) -> None:
        first, minimum, maximum, last = values
        previous = self._values.get(stage) if accumulate else None
        if previous is not None:
            first = previous[0]
            minimum = min(previous[1], minimum)
            maximum = max(previous[2], maximum)
        self._values[stage] = (first, minimum, maximum, last)

    def get(self, stage: str) -> tuple[_TMeasure, _TMeasure, _TMeasure, _TMeasure] | None:
        return self._values.get(stage)

    def payload(self) -> dict[str, list[_TMeasure]]:
        return {stage: list(self._values[stage]) for stage in sorted(self._values)}
