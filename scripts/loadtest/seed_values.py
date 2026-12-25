"""Deterministic value generators for the synthetic data a scenario declares.

Every shape here is generic: the scenario's ``seed`` block says which entity
types exist, how many, and what each property looks like. No generator knows
a domain.
"""

from __future__ import annotations

import random
from typing import Any


class SeedError(ValueError):
    """The ``seed`` block of a scenario is malformed."""


def static_value(spec: Any, index: int, count: int) -> Any:
    """One entity's static property value, a pure function of its position.

    ``index`` is the entity's 0-based position among ``count`` entities of its
    type, so a regenerated seed is identical and links between types are stable.
    """
    if not isinstance(spec, dict):
        return spec
    if "sequence" in spec:
        return int(spec["sequence"]) + index
    if "template" in spec:
        return str(spec["template"]).format(i=index + 1)
    if "cycle" in spec:
        values = spec["cycle"]
        return values[index % len(values)]
    if "int_range" in spec:
        low, high = spec["int_range"]
        return low + (index * 7919) % (high - low + 1)
    if "name_from" in spec:
        first, last = spec["name_from"]["first"], spec["name_from"]["last"]
        return f"{first[index % len(first)]} {last[(index // len(first)) % len(last)]}"
    raise SeedError(f"unknown static value spec: {sorted(spec)}")


def series_value(
    spec: dict[str, Any],
    *,
    statics: dict[str, Any],
    period: dict[str, Any],
    index: int,
    rng: random.Random,
    linked: dict[str, Any] | None,
) -> Any:
    """One time-series cell for one entity in one period."""
    if "copy" in spec:
        return statics[spec["copy"]]
    if "period" in spec:
        return period[spec["period"]]
    if "cycle" in spec:
        values = spec["cycle"]
        return values[index % len(values)]
    if "choice" in spec:
        return rng.choice(spec["choice"])
    if "uniform" in spec:
        low, high = spec["uniform"]
        return rng.uniform(low, high)
    if "link" in spec:
        if linked is None:
            raise SeedError("a link value needs the linked entity")
        return linked[spec["link"]["property"]]
    raise SeedError(f"unknown series value spec: {sorted(spec)}")


def link_index(spec: dict[str, Any], index: int, target_count: int) -> int:
    """Which entity of the linked type this entity belongs to."""
    group = int(spec["link"]["group_size"])
    return (index // group) % target_count
