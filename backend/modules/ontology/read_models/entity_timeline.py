"""The annotated relationship timeline for one entity.

A profile timeline answers "what was true about this entity, and when". The
relationship read model already carries that: every canonical edge holds a
valid-time interval, so a game the player appeared in is an edge whose interval
is a single instant, and a stint on a team is an edge whose interval is a range.
This module turns those edges into the two shapes a timeline can draw -- a
marker and a bar -- and groups them into lanes a person can read.

It is deliberately leaner than ``relationship_read_model_window_for_entity``.
That window hydrates contribution evidence and serializes every edge property
because a relationship list shows them; a timeline shows a name, a kind and an
interval, and nothing else. Loading evidence for two thousand edges to draw two
thousand tick marks is work with no reader, so this path skips it while going
through the same canonical window (row-level security plus the operation's
requirements on every edge and endpoint) and the same governed endpoint loader.

Boundedness is a property of the payload, not a hope. The scan is capped, each
lane emits at most ``max_annotations`` annotations, and a lane that overflows
returns a fixed-width density histogram instead so the UI can still draw where
the activity is and say plainly that it is showing a subset.
"""

from __future__ import annotations

import uuid
from bisect import bisect_right
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.read_models.relationship_hydration import relationships_by_id
from backend.modules.ontology.read_models.revision import canonical_relationship_window_for_entity
from backend.modules.ontology.read_models.service import _entities_by_id, _entity_name
from backend.modules.permissions.data_access.rules import AccessOperation

#: Widest relationship scan a single timeline read performs. An entity with more
#: edges than this is summarised rather than refused: ``truncated`` says so.
MAX_TIMELINE_SCAN = 5_000
DEFAULT_TIMELINE_SCAN = 2_000

#: Most annotations one lane puts on the wire. Past this a lane is a smear of
#: overlapping marks that no screen can separate, so density is the honest form.
DEFAULT_MAX_ANNOTATIONS = 500
MAX_ANNOTATIONS_CEILING = 2_000

#: Density histogram width. Fixed, so a truncated lane costs the same whether it
#: hides five hundred rows or fifty thousand.
DENSITY_BUCKETS = 120

#: Shown in place of a name the caller may not read. The edge itself is not the
#: secret -- the canonical window already gated that -- but the identity at its
#: far end can be, and a timeline must not leak it through a label.
RESTRICTED_LABEL = "Restricted"


@dataclass(frozen=True)
class TimelineAnnotation:
    """One thing that happened, placed on the timeline.

    ``kind`` is "event" when the fact held at a single instant and "span" when
    it held across a range. That distinction comes from the data, not from a
    guess: writers that date an edge from one observation set
    ``valid_from == valid_to``, and writers that state a window set them apart.
    """

    id: str
    kind: str
    label: str
    relationship_type: str
    relationship_label: str
    direction: str
    target_entity_id: str | None
    target_entity_type: str | None
    start: datetime
    end: datetime | None
    #: Which side of the interval the data never stated. An edge that says only
    #: "since 2023" is open at the end; one that says only "through 2019" is
    #: open at the start. One flag could not tell those apart, and the UI has to
    #: draw and filter them differently.
    open_start: bool
    open_end: bool


@dataclass(frozen=True)
class TimelineDensityBucket:
    start: datetime
    end: datetime
    count: int


@dataclass
class TimelineLane:
    """Every annotation of one relationship type in one direction."""

    key: str
    label: str
    relationship_type: str
    direction: str
    count: int
    annotations: list[TimelineAnnotation] = field(default_factory=list)
    density: list[TimelineDensityBucket] = field(default_factory=list)
    truncated: bool = False


@dataclass(frozen=True)
class EntityTimelineRead:
    entity_id: str
    start: datetime | None
    end: datetime | None
    has_open_ended: bool
    lanes: list[TimelineLane]
    undated_count: int
    scanned: int
    total: int
    truncated: bool

    def payload(self) -> dict[str, Any]:
        return asdict(self)


def read_entity_relationship_timeline(
    session: Session,
    entity: Entity,
    *,
    operation: AccessOperation = "read",
    scan_limit: int = DEFAULT_TIMELINE_SCAN,
    max_annotations: int = DEFAULT_MAX_ANNOTATIONS,
) -> EntityTimelineRead:
    """Return the annotated, bounded timeline for one entity's relationships."""

    scan = max(1, min(scan_limit, MAX_TIMELINE_SCAN))
    per_lane = max(1, min(max_annotations, MAX_ANNOTATIONS_CEILING))
    canonical_entity_id, canonical_rows, total = canonical_relationship_window_for_entity(
        session,
        entity.id,
        operation=operation,
        limit=scan,
        as_of=None,
    )
    if not canonical_rows:
        return EntityTimelineRead(
            entity_id=str(entity.id),
            start=None,
            end=None,
            has_open_ended=False,
            lanes=[],
            undated_count=0,
            scanned=0,
            total=total,
            truncated=False,
        )

    relationships = relationships_by_id(
        session,
        [row.relationship_id for row in canonical_rows],
        project_id=entity.project_id,
        tenant_id=entity.tenant_id,
    )
    endpoints = _entities_by_id(
        session,
        {
            endpoint_id
            for row in canonical_rows
            for endpoint_id in (row.canonical_from_entity_id, row.canonical_to_entity_id)
        },
        operation=operation,
    )

    by_lane: dict[str, list[TimelineAnnotation]] = defaultdict(list)
    lane_meta: dict[str, tuple[str, str]] = {}
    undated_count = 0
    scanned = 0
    for row in canonical_rows:
        relationship = relationships.get(row.relationship_id)
        if relationship is None:
            continue
        scanned += 1
        # An undated edge is counted, never placed: put at the epoch it would be
        # a fake mark in 1970 that stretches every other lane's axis to reach it.
        # Checked on the row first so undated edges skip the render entirely.
        if relationship.valid_from is None and relationship.valid_to is None:
            undated_count += 1
            continue
        annotation = _annotation(
            relationship,
            canonical_from_entity_id=row.canonical_from_entity_id,
            canonical_to_entity_id=row.canonical_to_entity_id,
            current_canonical_entity_id=canonical_entity_id,
            endpoints=endpoints,
        )
        if annotation is None:
            undated_count += 1
            continue
        key = f"{annotation.relationship_type}:{annotation.direction}"
        lane_meta[key] = (annotation.relationship_label, annotation.direction)
        by_lane[key].append(annotation)

    lanes = [
        _lane(key, lane_meta[key][0], annotations, per_lane) for key, annotations in by_lane.items()
    ]
    # Busiest first: the lane a person came to read is the one with the most in
    # it, and an entity can carry a dozen incidental single-edge lanes.
    lanes.sort(key=lambda lane: (-lane.count, lane.label, lane.key))

    placed = [annotation for annotations in by_lane.values() for annotation in annotations]
    start = min(annotation.start for annotation in placed) if placed else None
    ends = [annotation.end for annotation in placed if annotation.end is not None]
    starts = [annotation.start for annotation in placed]
    end = max([*ends, *starts]) if placed else None
    return EntityTimelineRead(
        entity_id=str(entity.id),
        start=start,
        end=end,
        has_open_ended=any(annotation.open_end for annotation in placed),
        lanes=lanes,
        undated_count=undated_count,
        scanned=scanned,
        total=total,
        truncated=total > scanned,
    )


def _annotation(
    relationship: EntityRelationship,
    *,
    canonical_from_entity_id: uuid.UUID,
    canonical_to_entity_id: uuid.UUID,
    current_canonical_entity_id: uuid.UUID | None,
    endpoints: dict[uuid.UUID, Entity],
) -> TimelineAnnotation | None:
    """Place one edge, or ``None`` when it has no interval to place.

    The canonical window already admitted the edge, so its structural interval
    and type are the caller's to see.
    """
    valid_from = relationship.valid_from
    end = relationship.valid_to
    start = valid_from or end
    if start is None:
        return None
    relationship_type = relationship.relationship_type
    direction = "connected"
    far_entity: Entity | None = None
    if current_canonical_entity_id == canonical_from_entity_id:
        direction = "outgoing"
        far_entity = endpoints.get(canonical_to_entity_id)
    elif current_canonical_entity_id == canonical_to_entity_id:
        direction = "incoming"
        far_entity = endpoints.get(canonical_from_entity_id)
    label = _entity_name(far_entity) if far_entity is not None else RESTRICTED_LABEL

    # An interval that opens AND closes at the same instant IS an instant. A
    # per-observation edge -- one game, one sighting -- is written that way, so
    # this is the rule that turns a season of games into markers rather than a
    # stack of zero-width bars. Both bounds have to be stated: an edge that only
    # says "through 2019" is a range whose start nobody recorded, and calling it
    # an event would assert a date the data never claimed.
    kind = "event" if valid_from is not None and end == valid_from else "span"
    return TimelineAnnotation(
        id=str(relationship.id),
        kind=kind,
        label=label,
        relationship_type=relationship_type,
        relationship_label=humanize_relationship_type(relationship_type),
        direction=direction,
        target_entity_id=str(far_entity.id) if far_entity is not None else None,
        target_entity_type=far_entity.entity_type if far_entity is not None else None,
        start=start,
        end=end,
        open_start=kind == "span" and valid_from is None,
        open_end=kind == "span" and end is None,
    )


def _lane(
    key: str,
    label: str,
    annotations: list[TimelineAnnotation],
    max_annotations: int,
) -> TimelineLane:
    annotations.sort(key=lambda annotation: (annotation.start, annotation.label))
    count = len(annotations)
    if count <= max_annotations:
        return TimelineLane(
            key=key,
            label=label,
            relationship_type=annotations[0].relationship_type,
            direction=annotations[0].direction,
            count=count,
            annotations=annotations,
        )
    # Spans survive the cap ahead of events: a handful of bars carry the shape
    # of a career, and dropping them to keep the five-hundredth tick mark would
    # lose the thing the timeline is for.
    spans = [annotation for annotation in annotations if annotation.kind == "span"]
    events = [annotation for annotation in annotations if annotation.kind == "event"]
    kept = spans[:max_annotations]
    kept.extend(_evenly_sampled(events, max_annotations - len(kept)))
    kept.sort(key=lambda annotation: (annotation.start, annotation.label))
    return TimelineLane(
        key=key,
        label=label,
        relationship_type=annotations[0].relationship_type,
        direction=annotations[0].direction,
        count=count,
        annotations=kept,
        density=_density(annotations),
        truncated=True,
    )


def _evenly_sampled(annotations: list[TimelineAnnotation], keep: int) -> list[TimelineAnnotation]:
    """Take ``keep`` annotations spread across the list rather than the first N.

    Keeping a prefix would show a player's first thirty games and claim the rest
    of the decade was empty. Spreading the sample keeps the shape truthful even
    though it is a sample.
    """

    if keep <= 0:
        return []
    if len(annotations) <= keep:
        return list(annotations)
    stride = len(annotations) / keep
    return [annotations[min(int(index * stride), len(annotations) - 1)] for index in range(keep)]


def _density(annotations: list[TimelineAnnotation]) -> list[TimelineDensityBucket]:
    """A fixed-width histogram of when this lane's annotations start."""

    starts = sorted(annotation.start for annotation in annotations)
    first, last = starts[0], starts[-1]
    total_seconds = (last - first).total_seconds()
    if total_seconds <= 0:
        return [TimelineDensityBucket(start=first, end=last, count=len(starts))]
    width = total_seconds / DENSITY_BUCKETS
    buckets: list[TimelineDensityBucket] = []
    cursor = 0
    for index in range(DENSITY_BUCKETS):
        edge_start = first + timedelta(seconds=index * width)
        edge_end = first + timedelta(seconds=(index + 1) * width)
        # The final bucket is closed so the last annotation lands inside it.
        upper = last if index == DENSITY_BUCKETS - 1 else edge_end
        next_cursor = bisect_right(starts, upper)
        if index == DENSITY_BUCKETS - 1:
            next_cursor = len(starts)
        buckets.append(
            TimelineDensityBucket(start=edge_start, end=edge_end, count=next_cursor - cursor)
        )
        cursor = next_cursor
    return buckets


def humanize_relationship_type(relationship_type: str) -> str:
    """``plays_for`` -> ``Plays for``.

    Relationship types are written for machines. A lane header is read by a
    person who has never heard the word "edge", so the wire carries the readable
    form and the raw type stays beside it for expert drill-down.
    """

    words = relationship_type.replace("_", " ").replace("-", " ").strip()
    if not words:
        return "Related to"
    return words[0].upper() + words[1:]


__all__ = [
    "DEFAULT_MAX_ANNOTATIONS",
    "DEFAULT_TIMELINE_SCAN",
    "DENSITY_BUCKETS",
    "EntityTimelineRead",
    "MAX_ANNOTATIONS_CEILING",
    "MAX_TIMELINE_SCAN",
    "TimelineAnnotation",
    "TimelineDensityBucket",
    "TimelineLane",
    "humanize_relationship_type",
    "read_entity_relationship_timeline",
]
