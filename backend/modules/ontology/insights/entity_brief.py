"""What an entity's neighbourhood says about it right now: the pure part.

An entity brief answers, from the ontology alone, the three questions an
operator asks when they click a mark: what does this touch, what is going on
around it at the moment, and how worried should I be. Everything here is a
function of rows the API layer has already read and policy-screened; nothing
in this module touches a session, so the arithmetic is testable without one.

The score is deliberately a SUM OF NAMED PARTS rather than a model output.
Each part says what it read and how much it contributed, and the response
carries the parts, so an operator can disagree with one number instead of
distrusting the whole. A learned score, when a model deployment has written
one onto the entity, rides alongside as its own row rather than being folded
in: the two answer different questions and blending them would hide both.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping, Optional, Sequence

from backend.modules.ontology.entity_types.time_binding import TimeBinding, parse_instant

#: Entities per relationship group in the response. A chokepoint carrying
#: five commodities shows all five; a country with 2,000 assets shows the
#: first six and the total, which is the number that matters at a glance.
GROUP_ENTITY_LIMIT = 6

#: A timed neighbour with no end is still "active" this long after it began:
#: an advisory issued last week is current, one from last spring is not.
ACTIVE_OPEN_ENDED_DAYS = 14

#: A timed neighbour that began, or ended, within this window is "recent":
#: over but worth knowing about.
RECENT_DAYS = 30

#: Score parts. Named here, once, and echoed into the response so the
#: weights are never a secret the client has to guess at.
LINKED_SCORE_WEIGHT = 0.5
ACTIVE_LINK_POINTS = 15
ACTIVE_LINK_CAP = 30
SIGNAL_POINTS = 2
SIGNAL_CAP = 20

SCORE_BANDS: tuple[tuple[int, str], ...] = (
    (25, "low"),
    (50, "elevated"),
    (75, "high"),
    (101, "severe"),
)


@dataclass(frozen=True)
class Neighbour:
    """One related entity, already policy-screened by the caller."""

    entity_id: str
    name: str
    entity_type: str
    relationship_type: str
    direction: str
    #: Policy- and marking-redacted properties, or ``None`` when the caller
    #: may see the edge but not the entity's properties.
    properties: Optional[Mapping[str, Any]] = None
    #: What is going on AROUND the neighbour, one hop further out: timed
    #: entities active beside it, and coverage naming it in the signal
    #: window. Counts only, never names, so the second ring explains a
    #: move ("Wheat: 3 active around it, 12 headlines") without listing
    #: entities the caller has not been screened for.
    active_count: int = 0
    mention_count: int = 0


#: Glance properties a caller may ask for at once.
GLANCE_PROPERTY_LIMIT = 8


def glance(
    properties: Optional[Mapping[str, Any]], glance_properties: Sequence[str]
) -> dict[str, Any]:
    """The named numeric readings this neighbour carries, in the order asked
    for. Only numbers: a glance is "Copper +4.9", "China 29.5", never a
    paragraph, and the card has one line per name."""

    if not properties or not glance_properties:
        return {}
    out: dict[str, Any] = {}
    for key in glance_properties:
        value = numeric(properties.get(key))
        if value is not None:
            out[key] = value
    return out


def group_relationships(
    neighbours: Sequence[Neighbour],
    *,
    per_group: int = GROUP_ENTITY_LIMIT,
    glance_properties: Sequence[str] = (),
    totals: Mapping[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Relationships as the operator reads them: "carries 5 commodities",
    "borders 1 country", "threatened by 2 hazards". One group per
    (type, direction), largest first, each naming its first few members,
    each member carrying whichever ``glance_properties`` it has a number for.

    ``totals`` is the true edge count per relationship type when the caller
    read a bounded window: a group that is its type's only direction reports
    that count rather than the rows it happened to receive.
    """

    groups: dict[tuple[str, str], list[Neighbour]] = {}
    for neighbour in neighbours:
        groups.setdefault((neighbour.relationship_type, neighbour.direction), []).append(neighbour)
    directions: dict[str, int] = {}
    for relationship_type, _direction in groups:
        directions[relationship_type] = directions.get(relationship_type, 0) + 1

    def total_of(relationship_type: str, members: Sequence[Neighbour]) -> int:
        known = (totals or {}).get(relationship_type)
        if known is not None and directions.get(relationship_type) == 1:
            return max(known, len(members))
        return len(members)

    ordered = sorted(groups.items(), key=lambda item: (-total_of(item[0][0], item[1]), item[0]))
    return [
        {
            "relationship_type": relationship_type,
            "direction": direction,
            "total": total_of(relationship_type, members),
            "entities": [
                {
                    "id": member.entity_id,
                    "name": member.name,
                    "entity_type": member.entity_type,
                    "glance": glance(member.properties, glance_properties),
                    "active_count": member.active_count,
                    "mention_count": member.mention_count,
                }
                for member in members[:per_group]
            ],
        }
        for (relationship_type, direction), members in ordered
    ]


def activity_bounds(
    properties: Optional[Mapping[str, Any]], binding: Optional[TimeBinding]
) -> tuple[Optional[datetime], Optional[datetime]]:
    """When a timed entity holds, read through its type's time binding."""

    if properties is None or binding is None:
        return None, None
    starts = (
        parse_instant(properties.get(binding.valid_from_property))
        if binding.valid_from_property
        else None
    )
    ends = (
        parse_instant(properties.get(binding.valid_to_property))
        if binding.valid_to_property
        else None
    )
    return starts, ends


def classify_activity(
    starts: Optional[datetime], ends: Optional[datetime], *, now: datetime
) -> Optional[str]:
    """``active`` while it holds, ``recent`` when it began or ended lately,
    ``None`` when it is history or undated. An open-ended start stays active
    for ``ACTIVE_OPEN_ENDED_DAYS``: the binding says when it began and
    nothing says it stopped, and treating that as active forever would make
    every advisory ever issued "current"."""

    if ends is not None:
        if ends >= now:
            return "active"
        return "recent" if ends >= now - timedelta(days=RECENT_DAYS) else None
    if starts is not None:
        if starts > now:
            return None
        if starts >= now - timedelta(days=ACTIVE_OPEN_ENDED_DAYS):
            return "active"
        return "recent" if starts >= now - timedelta(days=RECENT_DAYS) else None
    return None


def activity_thresholds(starts: Optional[datetime], ends: Optional[datetime]) -> list[datetime]:
    """Every instant at which ``classify_activity`` can change its answer for
    these bounds. Between two of them the classification holds."""

    if ends is not None:
        return [ends, ends + timedelta(days=RECENT_DAYS)]
    if starts is not None:
        return [
            starts,
            starts + timedelta(days=ACTIVE_OPEN_ENDED_DAYS),
            starts + timedelta(days=RECENT_DAYS),
        ]
    return []


def timed_activity(
    neighbours: Iterable[Neighbour],
    bindings: Mapping[str, TimeBinding],
    *,
    now: datetime,
    exclude_relationship_types: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Which related timed entities hold now, and which just did.

    ``exclude_relationship_types`` keeps coverage out of activity: a headline
    that names a chokepoint is a signal about it, not something happening to
    it, and a busy news week must not read as thirty active threats.
    """

    active: list[dict[str, Any]] = []
    recent = 0
    for neighbour in neighbours:
        if neighbour.relationship_type in exclude_relationship_types:
            continue
        binding = bindings.get(neighbour.entity_type)
        if binding is None:
            continue
        starts, ends = activity_bounds(neighbour.properties, binding)
        state = classify_activity(starts, ends, now=now)
        if state == "active":
            active.append(
                {
                    "id": neighbour.entity_id,
                    "name": neighbour.name,
                    "entity_type": neighbour.entity_type,
                    "relationship_type": neighbour.relationship_type,
                    "direction": neighbour.direction,
                    "starts": starts.isoformat() if starts else None,
                    "ends": ends.isoformat() if ends else None,
                }
            )
        elif state == "recent":
            recent += 1
    # Ending soonest first: the one about to lapse is the least interesting,
    # the one holding for a week is the one to plan around, and an
    # open-ended one (no end) is the most current of all.
    active.sort(key=lambda row: (row["ends"] is not None, row["ends"] or ""))
    return {"active": active, "recent_count": recent}


def numeric(value: Any) -> Optional[float]:
    """A property value as a number, or ``None``. Booleans are not numbers
    here: ``True`` is not a score of one."""

    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def learned_scores(properties: Optional[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Every numeric ``*_score`` property on the entity itself. This is where a
    model deployment's writeback lands (``model_inference`` writes its outputs
    to properties), so it is the brief's window onto learned scores without
    the brief knowing which deployment wrote them."""

    if not properties:
        return []
    rows = []
    for key in sorted(properties):
        if not key.endswith("_score"):
            continue
        value = numeric(properties[key])
        if value is not None:
            rows.append({"property": key, "value": value})
    return rows


def score_band(value: float) -> str:
    for ceiling, band in SCORE_BANDS:
        if value < ceiling:
            return band
    return SCORE_BANDS[-1][1]


def score_brief(
    *,
    score_property: Optional[str],
    own_properties: Optional[Mapping[str, Any]],
    neighbours: Sequence[Neighbour],
    active_count: int,
    signal_count: int,
) -> Optional[dict[str, Any]]:
    """The named-parts score, or ``None`` when there is nothing to score.

    ``None`` rather than zero: an entity with no scored neighbours, nothing
    active and no signals has not been found calm, it has been found
    unobserved, and a green zero would say the opposite.
    """

    components: list[dict[str, Any]] = []
    if score_property:
        readings: list[tuple[str, float]] = []
        own = numeric(own_properties.get(score_property)) if own_properties else None
        if own is not None:
            readings.append(("self", own))
        for neighbour in neighbours:
            value = (
                numeric(neighbour.properties.get(score_property)) if neighbour.properties else None
            )
            if value is not None:
                readings.append((neighbour.name, value))
        if readings:
            source, value = max(readings, key=lambda reading: reading[1])
            clamped = max(0.0, min(100.0, value))
            components.append(
                {
                    "key": "linked_score",
                    "property": score_property,
                    "value": value,
                    "source": source,
                    "readings": len(readings),
                    "weight": LINKED_SCORE_WEIGHT,
                    "contribution": round(clamped * LINKED_SCORE_WEIGHT, 1),
                }
            )
    if active_count > 0:
        components.append(
            {
                "key": "active_links",
                "value": active_count,
                "weight": ACTIVE_LINK_POINTS,
                "contribution": float(min(ACTIVE_LINK_CAP, active_count * ACTIVE_LINK_POINTS)),
            }
        )
    if signal_count > 0:
        components.append(
            {
                "key": "signals",
                "value": signal_count,
                "weight": SIGNAL_POINTS,
                "contribution": float(min(SIGNAL_CAP, signal_count * SIGNAL_POINTS)),
            }
        )
    if not components:
        return None
    total = min(100.0, sum(component["contribution"] for component in components))
    return {"value": round(total, 1), "band": score_band(total), "components": components}


def signal_patterns(
    entity_name: str, neighbour_names: Iterable[str], *, limit: int = 24
) -> list[str]:
    """Names worth searching timed entities for: the entity's own and its
    neighbours', longest first so "Strait of Hormuz" is tried before "Oil".
    Short names are left out -- "Wheat" in a headline is not a signal about a
    chokepoint that carries wheat, but "Bohai Strait" is. The caller escapes
    these for its own matcher."""

    seen: dict[str, None] = {}
    for name in [entity_name, *neighbour_names]:
        cleaned = " ".join(name.split())
        if len(cleaned) >= 4:
            seen.setdefault(cleaned, None)
    names = sorted(seen, key=lambda name: (-len(name), name))
    # The entity's own name always survives the cap.
    own = " ".join(entity_name.split())
    kept = names[:limit]
    if own and len(own) >= 4 and own not in kept:
        kept = [own, *kept[: limit - 1]]
    return kept
