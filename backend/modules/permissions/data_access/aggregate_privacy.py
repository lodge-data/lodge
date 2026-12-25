"""Deterministic disclosure checks for fixed-cohort benchmark cells.

The private ledger retains contributor sets and value fingerprints. Refining
previously released populations must not create a small distinguishable group;
updates receive the same check for the people whose contributions changed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Literal


class DisclosureRefused(ValueError):
    """The proposed release does not satisfy its approved disclosure policy."""


def canonical(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def unit_commitment(secret: bytes, value: Any) -> str:
    """Use one private project key across rules and versions, without raw IDs."""
    return hmac.new(secret, canonical(value).encode(), hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class PrivacyPolicy:
    operation: Literal["avg", "sum", "count", "min", "max"]
    min_units: int
    max_contributions: int
    max_dominance: Decimal
    min_changed_units: int
    bounds: tuple[Decimal, Decimal] | None

    def __post_init__(self) -> None:
        if self.min_units < 2 or self.min_changed_units < 2 or self.max_contributions < 1:
            raise ValueError("Disclosure thresholds must protect multiple people")
        if not Decimal(0) < self.max_dominance <= Decimal(1):
            raise ValueError("Dominance must be between zero and one")
        if self.operation != "count" and (
            self.bounds is None
            or not all(value.is_finite() for value in self.bounds)
            or self.bounds[0] >= self.bounds[1]
        ):
            raise ValueError("Numeric releases require finite increasing bounds")


@dataclass(frozen=True)
class Contribution:
    unit: str
    group: tuple[Any, ...]
    value: Any


@dataclass(frozen=True)
class ReleasedCell:
    group: tuple[Any, ...]
    value: int | str
    # This mapping is private evidence and must never enter a result serializer.
    unit_values: Mapping[str, tuple[str, ...]]
    min_units: int
    min_changed_units: int

    @property
    def units(self) -> frozenset[str]:
        return frozenset(self.unit_values)


@dataclass(frozen=True)
class DisclosureHistory:
    cells: Sequence[ReleasedCell] = ()
    changes: Sequence[frozenset[str]] = ()


@dataclass(frozen=True)
class ReleaseDecision:
    cells: tuple[ReleasedCell, ...]
    changes: tuple[frozenset[str], ...]


def _number(value: Any, policy: PrivacyPolicy) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise DisclosureRefused("A source contains an invalid numeric contribution")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise DisclosureRefused("A source contains an invalid numeric contribution") from exc
    if not number.is_finite():
        raise DisclosureRefused("A source contains an invalid numeric contribution")
    assert policy.bounds is not None
    # Clip before calculation and history comparison; the approved bounds define
    # every person's maximum influence, including values outside the range.
    return max(policy.bounds[0], min(number, policy.bounds[1]))


def _cell(
    group: tuple[Any, ...], units: Mapping[str, list[Decimal]], policy: PrivacyPolicy
) -> ReleasedCell | None:
    if len(units) < policy.min_units:
        return None
    numbers = [number for values in units.values() for number in values]
    magnitudes = [sum(abs(number) for number in values) for values in units.values()]
    total_magnitude = sum(magnitudes)
    if total_magnitude and max(magnitudes) / total_magnitude > policy.max_dominance:
        return None
    if policy.operation == "count":
        value: int | str = len(numbers)
    elif policy.operation in ("min", "max"):
        extreme = min(numbers) if policy.operation == "min" else max(numbers)
        # A unique extreme directly discloses one person's value despite a
        # large cohort. Require the extremum itself to have protected support.
        if sum(extreme in values for values in units.values()) < policy.min_units:
            return None
        value = str(extreme)
    else:
        total = sum(numbers)
        value = str(total / len(numbers) if policy.operation == "avg" else total)
    return ReleasedCell(
        group,
        value,
        {unit: tuple(sorted(str(value) for value in values)) for unit, values in units.items()},
        policy.min_units,
        policy.min_changed_units,
    )


def _protected_partition(sets: Sequence[frozenset[str]], threshold: int) -> None:
    """Every distinct membership signature must still contain enough people."""
    partitions: list[frozenset[str]] = []
    for members in sets:
        remaining = members
        refined: list[frozenset[str]] = []
        for partition in partitions:
            inside, outside = partition & members, partition - members
            if inside:
                refined.append(inside)
            if outside:
                refined.append(outside)
            remaining -= partition
        if remaining:
            refined.append(remaining)
        partitions = refined
        if any(len(partition) < threshold for partition in partitions):
            raise DisclosureRefused("This release could distinguish a protected small group")


def decide_release(
    rows: Iterable[Contribution], policy: PrivacyPolicy, history: DisclosureHistory
) -> ReleaseDecision:
    grouped: dict[str, tuple[tuple[Any, ...], dict[str, list[Decimal]]]] = {}
    unit_group: dict[str, str] = {}
    for row in rows:
        key = canonical(row.group)
        if row.unit in unit_group and unit_group[row.unit] != key:
            raise DisclosureRefused("Each person must belong to one approved result group")
        unit_group[row.unit] = key
        if key not in grouped:
            grouped[key] = (row.group, defaultdict(list))
        values = grouped[key][1][row.unit]
        values.append(Decimal(1) if policy.operation == "count" else _number(row.value, policy))
        if len(values) > policy.max_contributions:
            raise DisclosureRefused("A source exceeds the approved contribution limit")

    candidates = [
        (key, _cell(group, units, policy)) for key, (group, units) in sorted(grouped.items())
    ]
    cells = [cell for _key, cell in candidates if cell is not None]
    suppressed = sum(cell is None for _key, cell in candidates)
    if suppressed == 1 and cells:
        # No single suppressed remainder is recoverable from a grouped total.
        cells.remove(min(cells, key=lambda cell: (len(cell.units), canonical(cell.group))))
    changes: list[frozenset[str]] = []
    for cell in cells:
        for previous in history.cells:
            if cell.units != previous.units:
                continue
            changed = frozenset(
                unit for unit in cell.units if cell.unit_values[unit] != previous.unit_values[unit]
            )
            if changed:
                if len(changed) < max(policy.min_changed_units, previous.min_changed_units):
                    raise DisclosureRefused(
                        "Too few people's contributions changed for a new release"
                    )
                changes.append(changed)
    minimum = max([policy.min_units, *(cell.min_units for cell in history.cells)])
    _protected_partition(
        [
            *(cell.units for cell in history.cells),
            *history.changes,
            *(cell.units for cell in cells),
            *changes,
        ],
        minimum,
    )
    return ReleaseDecision(tuple(cells), tuple(changes))
