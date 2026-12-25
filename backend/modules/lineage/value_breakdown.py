"""Group a derived value's readable contributors into a breakdown.

The input is what the viewer may read (``value_breakdown_read``): each record's
name, type, status, readable properties and the one record it links to per
relationship type. Nothing here reads the database, so the grouping rules are
tested on plain values.

A dimension is offered only when it actually groups: two or more groups, fewer
groups than records, and a value on at least half the records. Dimensions the
app read come first, because they are what the value is about.
"""

from __future__ import annotations

import math
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import HTTPException, status

from backend.modules.lineage.value_breakdown_models import (
    BreakdownDimension,
    BreakdownField,
    BreakdownGroup,
    BreakdownHow,
    BreakdownMeasure,
    BreakdownRecord,
    BreakdownRecords,
    BreakdownRequest,
    DimensionKind,
)
from backend.modules.lineage.value_breakdown_values import (
    ValueKind,
    date_of,
    humanize,
    number_of,
    present,
    property_kind,
    text_of,
)

#: More groups than this and a dimension is a list, not a breakdown.
MAX_GROUPS = 200
#: Categories with more distinct values than this are free text.
MAX_CATEGORIES = 30
#: Longer average values are prose, not categories.
MAX_CATEGORY_LENGTH = 60
MAX_DIMENSIONS = 6
#: Properties profiled for dimensions, most common first.
MAX_PROFILED = 64
#: Columns the record table shows.
MAX_FIELDS = 8
#: A dimension must name a group for at least this share of records.
MIN_COVERAGE = 0.5
#: Dates spanning more months than this group by year.
MAX_MONTH_SPAN = 36


@dataclass(frozen=True)
class Related:
    entity_id: uuid.UUID
    name: str | None


@dataclass(frozen=True)
class Contributor:
    """One readable record that fed the value, as the viewer may see it."""

    id: uuid.UUID
    kind: Literal["entity", "relationship"]
    name: str | None
    type: str
    type_label: str
    state: str | None
    state_label: str | None
    #: Readable properties only; withheld ones are absent.
    properties: Mapping[str, Any]
    #: The single record linked per relationship type, when there is exactly one.
    related: Mapping[str, Related] = field(default_factory=dict)
    #: The properties the value read from this record, in the order it read them.
    read: tuple[str, ...] = ()


@dataclass(frozen=True)
class Population:
    """Everything the breakdown is computed over."""

    contributors: Sequence[Contributor]
    #: Property name -> declared value type (``number``, ``date``, ...).
    value_types: Mapping[str, str]
    #: Property name -> display name, where one is declared.
    property_labels: Mapping[str, str]
    #: Relationship type -> label of the records it links to.
    related_labels: Mapping[str, str]
    #: Property -> readable contributors whose value of it this viewer may not see.
    withheld_values: Mapping[str, int]


def _related_name(relationship: str) -> Callable[[Contributor], str | None]:
    """The name of the record each contributor is linked to by ``relationship``."""

    def name_of(contributor: Contributor) -> str | None:
        related = contributor.related.get(relationship)
        return related.name if related else None

    return name_of


class Breakdown:
    """One request's breakdown over a population of readable contributors."""

    def __init__(
        self, population: Population, ref_properties: Sequence[str], how: BreakdownHow | None
    ) -> None:
        self.population = population
        self.ref_properties = list(dict.fromkeys(ref_properties))
        self.how = how
        self.kinds = self._profile()
        self.measure = self._measure()
        # Each contributor's measure, parsed once: every grouping, total and
        # ordering reads it.
        self._measures: dict[tuple[str, uuid.UUID], float | None] = (
            {
                (c.kind, c.id): number_of(c.properties.get(self.measure))
                for c in population.contributors
            }
            if self.measure
            else {}
        )

    # -- profiling -------------------------------------------------------

    def _profile(self) -> dict[str, ValueKind]:
        counts: dict[str, int] = defaultdict(int)
        for contributor in self.population.contributors:
            for name, value in contributor.properties.items():
                if present(value):
                    counts[name] += 1
        names = sorted(counts, key=lambda name: (-counts[name], name))[:MAX_PROFILED]
        names += [name for name in self.ref_properties if name not in names]
        return {
            name: property_kind(
                name,
                [c.properties.get(name) for c in self.population.contributors],
                self.population.value_types.get(name),
            )
            for name in names
        }

    def _measure(self) -> str | None:
        """The numeric property the value is about: the app's, else the one it read."""

        if self.how is not None and self.how.measure:
            return self.how.measure
        if self.how is not None and self.how.op in ("count", "completeness"):
            return None
        for name in self.ref_properties:
            if self.kinds.get(name) == "number":
                return name
        return None

    def label(self, name: str) -> str:
        return self.population.property_labels.get(name) or humanize(name)

    def measure_of(self, contributor: Contributor) -> float | None:
        return self._measures.get((contributor.kind, contributor.id))

    # -- dimensions ------------------------------------------------------

    def key_of(self, dimension: str) -> Callable[[Contributor], str]:
        """The group key each contributor has in ``dimension`` ("" when none)."""

        if dimension == "type":
            return lambda c: c.type
        if dimension == "state":
            return lambda c: c.state or ""
        prefix, _, name = dimension.partition(":")
        if not name:
            raise _unknown(dimension)
        if prefix == "rel":
            return lambda c: str(c.related[name].entity_id) if name in c.related else ""
        if prefix == "prop":
            return lambda c: text_of(c.properties.get(name)) or ""
        if prefix == "month":
            return lambda c: (date_of(c.properties.get(name)) or "")[:7]
        if prefix == "year":
            return lambda c: (date_of(c.properties.get(name)) or "")[:4]
        raise _unknown(dimension)

    def _groups(
        self,
        population: Sequence[Contributor],
        key: Callable[[Contributor], str],
        label: Callable[[Contributor], str | None],
        related: str | None = None,
    ) -> list[BreakdownGroup]:
        counts: dict[str, int] = defaultdict(int)
        totals: dict[str, float] = defaultdict(float)
        measured: dict[str, bool] = defaultdict(bool)
        labels: dict[str, str | None] = {}
        for contributor in population:
            group = key(contributor)
            counts[group] += 1
            labels.setdefault(group, label(contributor) if group else None)
            value = self.measure_of(contributor)
            if value is not None:
                totals[group] += value
                measured[group] = True
        groups = [
            BreakdownGroup(
                key=group,
                label=labels[group],
                count=count,
                total=totals[group]
                if self.measure and measured[group]
                else (0.0 if self.measure else None),
                entity_id=uuid.UUID(group) if related and group else None,
            )
            for group, count in counts.items()
        ]
        return sorted(
            groups,
            key=lambda g: (
                g.key == "",
                -(g.total or 0.0) if self.measure else 0,
                -g.count,
                g.label or g.key,
            ),
        )

    @staticmethod
    def _groups_well(groups: Sequence[BreakdownGroup], size: int, limit: int) -> bool:
        named = [group for group in groups if group.key]
        covered = sum(group.count for group in named)
        return 2 <= len(named) <= limit and len(named) < size and covered >= MIN_COVERAGE * size

    def dimensions(
        self, population: Sequence[Contributor], used: set[str], *, related_only: bool = False
    ) -> list[BreakdownDimension]:
        """The ways ``population`` splits well, ``used`` ones excepted; with
        ``related_only``, only the linked-record splits (the table's columns)."""
        size = len(population)
        if size < 2:
            return []
        found: list[BreakdownDimension] = []

        def offer(
            dimension: str,
            label: str,
            kind: DimensionKind,
            name_of: Callable[[Contributor], str | None],
            limit: int = MAX_GROUPS,
            related: str | None = None,
        ) -> None:
            if dimension in used or len(found) >= MAX_DIMENSIONS:
                return
            groups = self._groups(population, self.key_of(dimension), name_of, related)
            if self._groups_well(groups, size, limit):
                found.append(
                    BreakdownDimension(id=dimension, label=label, kind=kind, groups=groups)
                )

        if not related_only:
            offer("type", "Record type", "type", lambda c: c.type_label)
            offer("state", "Status", "state", lambda c: c.state_label)
        for relationship, label in sorted(
            self.population.related_labels.items(), key=lambda item: item[1]
        ):
            offer(
                f"rel:{relationship}",
                label,
                "related",
                _related_name(relationship),
                related=relationship,
            )
        if related_only:
            return found
        read = [name for name in self.ref_properties if name in self.kinds]
        others = [name for name in self.kinds if name not in read]
        for names in (read, others):
            for name in names:
                if name == self.measure:
                    continue
                self._offer_property(population, name, offer)
        return found

    def _offer_property(
        self,
        population: Sequence[Contributor],
        name: str,
        offer: Callable[..., None],
    ) -> None:
        kind = self.kinds[name]
        label = self.label(name)
        if kind == "date":
            months = {d[:7] for c in population if (d := date_of(c.properties.get(name)))}
            if months:
                first, last = min(months), max(months)
                span = (int(last[:4]) - int(first[:4])) * 12 + int(last[5:]) - int(first[5:])
                if span > MAX_MONTH_SPAN:
                    offer(f"year:{name}", label, "year", lambda c: None)
                else:
                    offer(f"month:{name}", label, "month", lambda c: None)
            return
        if kind == "boolean":
            offer(f"prop:{name}", label, "boolean", lambda c: None)
            return
        if kind != "text":
            return
        texts = [text for c in population if (text := text_of(c.properties.get(name)))]
        if not texts or sum(map(len, texts)) / len(texts) > MAX_CATEGORY_LENGTH:
            return
        offer(
            f"prop:{name}",
            label,
            "category",
            lambda c: text_of(c.properties.get(name)),
            MAX_CATEGORIES,
        )

    # -- records ---------------------------------------------------------

    def fields(self, dimensions: Iterable[BreakdownDimension]) -> list[BreakdownField]:
        """The record table's columns: the measure, what the app read, then the groupings."""

        out: list[BreakdownField] = []

        def add(name: str, label: str, kind: ValueKind) -> None:
            if len(out) < MAX_FIELDS and all(existing.name != name for existing in out):
                value_type = kind if kind in ("number", "date", "boolean") else "text"
                out.append(BreakdownField(name=name, label=label, value_type=value_type))  # type: ignore[arg-type]

        if self.measure:
            add(_measure_field(self.measure), self.label(self.measure), "number")
        for name in self.ref_properties:
            if self.kinds.get(name) in ("number", "date", "boolean", "text"):
                add(f"prop:{name}", self.label(name), self.kinds[name])
        if any(c.state for c in self.population.contributors):
            add("state", "Status", "text")
        for dimension in dimensions:
            if dimension.kind == "related":
                add(dimension.id, dimension.label, "text")
        return out

    def value_of(self, contributor: Contributor, name: str) -> Any:
        if name == "state":
            return contributor.state_label
        prefix, _, rest = name.partition(":")
        if prefix == "rel":
            related = contributor.related.get(rest)
            return related.name if related else None
        value = contributor.properties.get(rest)
        kind = self.kinds.get(rest)
        if kind == "number":
            return number_of(value)
        if kind == "date":
            return date_of(value)
        return value if isinstance(value, (str, int, float, bool)) else text_of(value)

    def record(self, contributor: Contributor, fields: Sequence[BreakdownField]) -> BreakdownRecord:
        return BreakdownRecord(
            id=contributor.id,
            kind=contributor.kind,
            name=contributor.name,
            type_label=contributor.type_label,
            measure=self.measure_of(contributor),
            property=self.measure
            if self.measure in contributor.read
            else next(iter(contributor.read), None),
            values={item.name: self.value_of(contributor, item.name) for item in fields},
        )

    def matches(
        self, contributor: Contributor, needle: str, fields: Sequence[BreakdownField]
    ) -> bool:
        texts = [contributor.name or "", contributor.type_label]
        texts += [text_of(self.value_of(contributor, item.name)) or "" for item in fields]
        return any(needle in text.casefold() for text in texts)

    def ordered(
        self, population: list[Contributor], sort: str, order: str, fields: Sequence[BreakdownField]
    ) -> list[Contributor]:
        descending = order == "desc"
        if sort == "impact" and self.measure:
            measured = [(self.measure_of(c), c) for c in population]
            with_value = [(m, c) for m, c in measured if m is not None]
            without = [c for m, c in measured if m is None]
            with_value.sort(key=lambda pair: (-pair[0], (pair[1].name or "").casefold()))
            without.sort(key=lambda c: (c.name or "").casefold())
            return [c for _, c in with_value] + without
        if sort in ("impact", "name"):
            return sorted(
                population,
                key=lambda c: (c.name or "").casefold(),
                reverse=descending and sort == "name",
            )
        if sort.startswith("field:") and any(item.name == sort[6:] for item in fields):
            name = sort[6:]
            valued = [(self.value_of(c, name), c) for c in population]
            present = [(v, c) for v, c in valued if v is not None]
            missing = [c for v, c in valued if v is None]
            present.sort(key=lambda pair: _sortable(pair[0]), reverse=descending)
            return [c for _, c in present] + missing
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Unknown sort {sort!r}"
        )


def _measure_field(measure: str) -> str:
    """The record-table column that holds the measure."""

    return f"prop:{measure}"


def _sortable(value: Any) -> tuple[int, Any]:
    if isinstance(value, bool):
        return (0, int(value))
    if isinstance(value, (int, float)):
        return (0, value)
    return (1, str(value).casefold())


def _unknown(dimension: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Unknown dimension {dimension!r}"
    )


def compute_breakdown(population: Population, body: BreakdownRequest) -> dict[str, Any]:
    """The breakdown fields of the response for ``body`` (contributor counts excepted)."""

    breakdown = Breakdown(
        population, [name for ref in body.refs for name in ref.property_names], body.how
    )
    current = list(population.contributors)
    used: set[str] = set()
    for step in body.path:
        key = breakdown.key_of(step.dimension)
        current = [c for c in current if key(c) == step.key]
        used.add(step.dimension)
    dimensions = breakdown.dimensions(current, used)
    # The table's linked-record columns are the same at every drill level:
    # those that split the whole population.
    columns = (
        dimensions
        if not body.path
        else breakdown.dimensions(population.contributors, set(), related_only=True)
    )
    fields = breakdown.fields(columns + dimensions)
    listed = current
    if body.search and body.search.strip():
        needle = body.search.strip().casefold()
        listed = [c for c in current if breakdown.matches(c, needle, fields)]
    ordered = breakdown.ordered(listed, body.sort, body.order, fields)
    page = ordered[body.offset : body.offset + body.limit]
    measured = [value for c in current if (value := breakdown.measure_of(c)) is not None]
    everything = [
        value for c in population.contributors if (value := breakdown.measure_of(c)) is not None
    ]
    types = breakdown._groups(population.contributors, lambda c: c.type, lambda c: c.type_label)
    return {
        "types": types,
        "reads": [
            BreakdownField(
                name=name,
                label=breakdown.label(name),
                value_type=kind
                if (kind := breakdown.kinds.get(name, "text")) in ("number", "date", "boolean")
                else "text",  # type: ignore[arg-type]
            )
            for name in breakdown.ref_properties
        ],
        "measure": BreakdownMeasure(
            name=breakdown.measure,
            field=_measure_field(breakdown.measure),
            label=breakdown.label(breakdown.measure),
            total=math.fsum(everything),
            counted=len(everything),
            withheld=population.withheld_values.get(breakdown.measure, 0),
        )
        if breakdown.measure
        else None,
        "filtered": len(current),
        "filtered_total": math.fsum(measured) if breakdown.measure else None,
        "dimensions": dimensions,
        "fields": fields,
        "records": BreakdownRecords(
            items=[breakdown.record(c, fields) for c in page],
            total=len(listed),
            offset=body.offset,
            has_more=body.offset + len(page) < len(listed),
        ),
    }


__all__ = [
    "Contributor",
    "Population",
    "Related",
    "compute_breakdown",
]
