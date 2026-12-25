"""The entity brief, computed: what an entity touches, what is going on
around it, and a score made of named parts. The API route authenticates
and audits; the scheduled scorer records; both read through here so the
number on the card and the number in the history are the same number."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Mapping, Optional, Sequence

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types.time_binding import (
    TimeBinding,
    time_bindings_for_project,
)
from backend.modules.ontology.geo.bindings import geo_bindings_for_project
from backend.modules.ontology.insights.entity_brief import (
    Neighbour,
    activity_bounds,
    activity_thresholds,
    group_relationships,
    learned_scores,
    score_brief,
    signal_patterns,
    timed_activity,
)
from backend.modules.ontology.insights.freshness import ChangeHorizon
from backend.modules.ontology.insights.nearby import nearby_active
from backend.modules.ontology.insights.read_context import BriefReadContext
from backend.modules.ontology.insights.service import (
    BRIEF_RELATIONSHIP_LIMIT,
    MENTION_WINDOW_LIMIT,
    SIGNAL_LIMIT,
    _linked_signal_candidates,
    _signal_instant,
    brief_score_trend,
    neighbour_surroundings,
    screened_properties,
)
from backend.modules.ontology.insights.signal_candidates import signal_candidates
from backend.modules.ontology.mentions.text_mention import text_mention_relationship_types
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_type_windows,
)


def compute_entity_brief(
    session: Session,
    *,
    entity: Entity,
    project: Project,
    score_property: Optional[str],
    signal_days: int,
    now: datetime,
    glance_properties: Sequence[str] = (),
    include_nearby: bool = False,
    score_only: bool = False,
    relationship_window: tuple[list[dict[str, Any]], dict[str, int]] | None = None,
    nearby_context: dict[str, Any] | None = None,
    trend_context: dict[str, Any] | None = None,
    signal_context: list[tuple[Entity, str]] | None = None,
    read_context: BriefReadContext | None = None,
    mention_types_context: Sequence[RelationshipTypeDefinition] | None = None,
    changes: ChangeHorizon | None = None,
) -> dict[str, Any]:
    """The brief as this reader may see it. Every read runs on ``session``, so
    row-level security decides which neighbours, signals and nearby records
    appear and which protected values they carry; a public read also drops
    what is not released for embedding. ``glance_properties`` names the
    numbers each neighbour is shown with.
    ``include_nearby`` adds what is active within reach of the entity's own
    position, edge or no edge; the scorer leaves it out because distance is
    context, not a component. The scheduled scorer requests ``score_only``
    to omit presentation reads after computing the same governed score.
    ``changes`` receives the earliest instant any comparison against ``now``
    made here can change its answer, so a stored copy knows when it lapses."""

    # Relationship types that link coverage to what it names. Their edges
    # are signals, not activity, and where they exist the graph answers
    # "what names it" better than a name scan does.
    all_mention_types = (
        mention_types_context
        if mention_types_context is not None
        else text_mention_relationship_types(
            session, project_id=project.id, tenant_id=project.tenant_id
        )
    )
    mention_types = [
        row.name for row in all_mention_types if row.to_entity_type in ("*", entity.entity_type)
    ]

    window_rows, totals = (
        relationship_window
        if relationship_window is not None
        else relationship_read_model_type_windows(
            session,
            entity,
            limit_per_type=BRIEF_RELATIONSHIP_LIMIT,
            type_limits={name: MENTION_WINDOW_LIMIT for name in mention_types},
        )
    )
    neighbour_ids: list[uuid.UUID] = []
    for row in window_rows:
        raw = row.get("entity_id")
        try:
            neighbour_ids.append(uuid.UUID(str(raw)))
        except (TypeError, ValueError):
            continue
    context = (
        read_context
        if read_context is not None
        and read_context.covers(session, project, entity_ids=[entity.id, *neighbour_ids])
        else None
    )
    screened: Mapping[uuid.UUID, dict[str, Any]]
    if context is not None:
        neighbour_rows = context.entities
        screened = context.screened
    else:
        neighbour_rows = (
            {
                row.id: row
                for row in session.exec(select(Entity).where(col(Entity.id).in_(neighbour_ids)))
            }
            if neighbour_ids
            else {}
        )
        screened = screened_properties(session, project.id, [entity, *neighbour_rows.values()])
    own_properties = screened.get(entity.id)
    neighbours: list[Neighbour] = []
    for row in window_rows:
        try:
            neighbour_id = uuid.UUID(str(row.get("entity_id")))
        except (TypeError, ValueError):
            continue
        loaded = neighbour_rows.get(neighbour_id)
        neighbours.append(
            Neighbour(
                entity_id=str(neighbour_id),
                name=str(row.get("entity_name") or ""),
                entity_type=str(row.get("entity_type") or ""),
                relationship_type=str(row.get("relationship_type") or ""),
                direction=str(row.get("direction") or ""),
                properties=screened.get(neighbour_id) if loaded is not None else None,
            )
        )

    bindings = time_bindings_for_project(
        session, project_id=project.id, tenant_id=project.tenant_id
    )
    activity = timed_activity(
        neighbours,
        bindings,
        now=now,
        exclude_relationship_types=frozenset(mention_types),
    )
    if changes is not None:
        for neighbour in neighbours:
            if neighbour.relationship_type in mention_types:
                continue
            changes.note(
                *activity_thresholds(
                    *activity_bounds(neighbour.properties, bindings.get(neighbour.entity_type))
                )
            )

    since = now - timedelta(days=signal_days)
    signal_source = "text_mention" if mention_types else "name_scan"
    linked_total = 0
    if mention_types:
        candidates, linked_total, oldest_linked = _linked_signal_candidates(
            session,
            project_id=project.id,
            entity_id=entity.id,
            mention_types=mention_types,
            since=since,
        )
        if changes is not None and oldest_linked is not None:
            changes.note(oldest_linked + (now - since))
    elif signal_context is not None:
        candidates = signal_context
    else:
        candidates = signal_candidates(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            exclude_id=entity.id,
            timed_types=sorted(bindings),
            patterns=signal_patterns(entity.canonical_name, (row.name for row in neighbours)),
            since=since,
        )
    if context is not None and context.covers(
        session, project, entity_ids=[candidate.id for candidate, _ in candidates]
    ):
        signal_screened = context.screened
    else:
        signal_screened = screened_properties(
            session, project.id, [candidate for candidate, _ in candidates]
        )
    signals: list[dict[str, Any]] = []
    for candidate, matched in candidates:
        properties = signal_screened.get(candidate.id)
        if properties is None:
            continue
        at = _signal_instant(properties, bindings.get(candidate.entity_type), candidate.updated_at)
        if changes is not None:
            # The candidate query windows on the stored valid time, the list on
            # the bound property; either leaving the window changes the card.
            claimed = candidate.valid_from or candidate.updated_at
            changes.note(at + (now - since), claimed + (now - since) if claimed else None)
        if at < since:
            continue
        signals.append(
            {
                "id": str(candidate.id),
                "name": candidate.canonical_name,
                "entity_type": candidate.entity_type,
                "at": at.isoformat(),
                "matched": matched,
            }
        )
    signals.sort(key=lambda row: row["at"], reverse=True)
    signal_total = max(linked_total, len(signals))
    signals = signals[:SIGNAL_LIMIT]

    score = score_brief(
        score_property=score_property,
        own_properties=own_properties,
        neighbours=neighbours,
        active_count=len(activity["active"]),
        signal_count=signal_total,
    )
    if score_only:
        return {"score": score}
    brief: dict[str, Any] = {
        "id": str(entity.id),
        "entity_type": entity.entity_type,
        "canonical_name": entity.canonical_name,
        "as_of": now.isoformat(),
        "score": score,
        "learned_scores": learned_scores(own_properties),
        "relationships": group_relationships(
            neighbour_surroundings(
                session,
                neighbours,
                project_id=project.id,
                tenant_id=project.tenant_id,
                subject_id=entity.id,
                timed_types=sorted(bindings),
                mention_types=[row.name for row in all_mention_types],
                since=since,
                now=now,
                changes=changes,
            ),
            glance_properties=glance_properties,
            totals=totals,
        ),
        "relationships_total": sum(totals.values()),
        "activity": activity,
        "signals": signals,
        "signal_total": signal_total,
        "signal_source": signal_source,
        "signal_days": signal_days,
        "timed_types": sorted(bindings),
        "trend": (
            trend_context
            if trend_context is not None
            else brief_score_trend(session, entity=entity, now=now)
        ),
    }
    if include_nearby:
        brief["nearby"] = _screened_nearby(
            session,
            entity=entity,
            project=project,
            own_properties=own_properties,
            time_bindings=bindings,
            now=now,
            prepared_context=nearby_context,
            read_context=context,
            changes=changes,
        )
    return brief


def _screened_nearby(
    session: Session,
    *,
    entity: Entity,
    project: Project,
    own_properties: Optional[dict[str, Any]],
    time_bindings: dict[str, TimeBinding],
    now: datetime,
    prepared_context: dict[str, Any] | None = None,
    read_context: BriefReadContext | None = None,
    changes: ChangeHorizon | None = None,
) -> dict[str, Any]:
    """What is active within reach, screened like every other row here: a hit
    the reader's connection cannot read, or a public read may not embed, is
    dropped and the total reduced. The subject's own position is read from
    the properties this reader may see, so a withheld geometry places
    nothing."""

    geo_bindings = geo_bindings_for_project(
        session, project_id=project.id, tenant_id=project.tenant_id
    )
    found = (
        prepared_context
        if prepared_context is not None
        else nearby_active(
            session,
            entity_id=entity.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            subject_binding=geo_bindings.get(entity.entity_type),
            subject_properties=own_properties,
            geo_bindings=geo_bindings,
            time_bindings=time_bindings,
            now=now,
            changes=changes,
        )
    )
    if not found["active"]:
        return found
    ids = [uuid.UUID(row["id"]) for row in found["active"]]
    screened: Mapping[uuid.UUID, dict[str, Any]]
    if read_context is not None and read_context.covers(session, project, entity_ids=ids):
        loaded, screened = read_context.entities, read_context.screened
    else:
        loaded = {
            row.id: row for row in session.exec(select(Entity).where(col(Entity.id).in_(ids))).all()
        }
        screened = screened_properties(session, project.id, list(loaded.values()))
    kept: list[dict[str, Any]] = []
    for row in found["active"]:
        row_id = uuid.UUID(row["id"])
        if loaded.get(row_id) is None or row_id not in screened:
            continue
        kept.append(row)
    withheld = len(found["active"]) - len(kept)
    found["active"] = kept
    found["total"] = max(0, int(found["total"]) - withheld)
    return found
