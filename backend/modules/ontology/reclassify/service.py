"""Project-scoped, reversible entity reclassification driven by the type DAG.

The general, normal-path capability behind ``backend/scripts/reclassify_entities``.
Given a project and a PARENT type in that project's ``entity_type_definitions``
DAG, it classifies every entity currently typed as the parent (or as one of the
parent's existing subtypes, re-checked) into the most specific matching subtype,
using only the operator's own definitions (see :mod:`.matching`). It is a
classification pass, not entity resolution: each entity is decided from its OWN
name in isolation; nothing is compared or merged between entities.

Reversibility. ``--apply`` stamps every reclassified row with a provenance
marker in ``properties`` (:data:`KEY_RECLASSIFIED_BY`, the prior type in
:data:`KEY_RECLASSIFIED_FROM`, the matched :data:`KEY_RECLASSIFIED_SIGNAL`, the
scanned parent in :data:`KEY_RECLASSIFIED_PARENT`, and the timestamp). ``--down``
reverts *only* rows carrying this marker for the given parent back to their
recorded prior type and strips the marker; it never touches a row this pass did
not stamp.

Missing/deprecated-subtype safety. Candidate subtypes are gathered from live
(non-deprecated) definitions. An entity whose name matches ONLY a deprecated
subtype is SKIPPED (reported + warned) and left as-is -- never applied to a
non-live target, never a crash. A parent with no live children reclassifies
nothing.

Idempotent. A reclassified row is stamped and (usually) leaves the parent's
scan set, so a second ``--apply`` is a no-op; a second ``--down`` after a full
revert is a no-op.
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.bindings import geo_bindings_for_project
from backend.modules.ontology.geo.writer import sync_geo_positions_for_entities
from backend.modules.ontology.reclassify.matching import (
    OUTCOME_AMBIGUOUS,
    OUTCOME_CLASSIFIED,
    SubtypeCandidate,
    classify_entity,
)
from backend.modules.ontology.vocabulary_resolution.type_embeddings import (
    TypeEmbeddingContext,
)

# Provenance marker written into a reclassified entity's ``properties`` so
# ``--down`` can revert precisely and touch nothing it did not stamp.
RECLASSIFY_MARKER = "reclassify_entities"
KEY_RECLASSIFIED_BY = "reclassified_by"
KEY_RECLASSIFIED_FROM = "reclassified_from"
KEY_RECLASSIFIED_SIGNAL = "reclassified_signal"
KEY_RECLASSIFIED_PARENT = "reclassified_parent"
KEY_RECLASSIFIED_AT = "reclassified_at"
MARKER_KEYS: frozenset[str] = frozenset(
    {
        KEY_RECLASSIFIED_BY,
        KEY_RECLASSIFIED_FROM,
        KEY_RECLASSIFIED_SIGNAL,
        KEY_RECLASSIFIED_PARENT,
        KEY_RECLASSIFIED_AT,
    }
)

# How many example rows to surface per bucket in the human summary.
SAMPLE_LIMIT = 15

# Entities per re-placement flush after a bulk type change.
_GEO_REPLACE_CHUNK = 500


@dataclass
class Change:
    """One proposed (or applied) reclassification of a single entity."""

    entity_id: str
    name: str
    from_type: str
    to_type: str
    signal: str | None

    def as_dict(self) -> dict[str, str]:
        out = {
            "id": self.entity_id,
            "name": self.name,
            "from_type": self.from_type,
            "to_type": self.to_type,
        }
        if self.signal is not None:
            out["signal"] = self.signal
        return out


@dataclass
class Skip:
    """An entity that matched only a deprecated/unavailable subtype."""

    entity_id: str
    name: str
    from_type: str
    would_be_type: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {
            "id": self.entity_id,
            "name": self.name,
            "from_type": self.from_type,
            "would_be_type": self.would_be_type,
            "reason": self.reason,
        }


@dataclass
class Ambiguous:
    """An entity that matched two or more equally specific subtypes."""

    entity_id: str
    name: str
    from_type: str
    between: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.entity_id,
            "name": self.name,
            "from_type": self.from_type,
            "ambiguous_between": list(self.between),
        }


@dataclass
class ReclassifyPlan:
    """The full (forward or inverse) reclassification plan for one parent."""

    project_id: str
    parent_type: str
    direction: str
    applied: bool
    live_subtypes: list[str] = field(default_factory=list)
    deprecated_subtypes: list[str] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    skips: list[Skip] = field(default_factory=list)
    ambiguous: list[Ambiguous] = field(default_factory=list)
    scanned: dict[str, int] = field(default_factory=dict)
    stayed: dict[str, int] = field(default_factory=dict)
    already_correct: int = 0

    def _classified_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {name: 0 for name in self.live_subtypes}
        for change in self.changes:
            counts[change.to_type] = counts.get(change.to_type, 0) + 1
        return counts

    def _classified_counts_by_signal(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for change in self.changes:
            key = change.signal or "revert"
            counts[key] = counts.get(key, 0) + 1
        return counts

    def _skip_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for skip in self.skips:
            counts[skip.would_be_type] = counts.get(skip.would_be_type, 0) + 1
        return counts

    def _samples(self) -> dict[str, list[dict[str, str]]]:
        by_target: dict[str, list[dict[str, str]]] = {}
        for change in sorted(self.changes, key=lambda c: (c.to_type, c.name.lower())):
            bucket = by_target.setdefault(change.to_type, [])
            if len(bucket) < SAMPLE_LIMIT:
                bucket.append(change.as_dict())
        return by_target

    def report(self) -> dict[str, Any]:
        """Machine-readable diff: counts + samples + the FULL change list."""

        return {
            "project_id": self.project_id,
            "parent_type": self.parent_type,
            "direction": self.direction,
            "applied": self.applied,
            "scanned": self.scanned,
            "live_subtypes": sorted(self.live_subtypes),
            "deprecated_subtypes": sorted(self.deprecated_subtypes),
            "change_count": len(self.changes),
            "classified_counts": self._classified_counts(),
            "classified_counts_by_signal": self._classified_counts_by_signal(),
            "stayed_counts": self.stayed,
            "already_correct": self.already_correct,
            "ambiguous_count": len(self.ambiguous),
            "skipped_counts": self._skip_counts(),
            "samples": self._samples(),
            "ambiguous_samples": [a.as_dict() for a in self.ambiguous[:SAMPLE_LIMIT]],
            "skip_samples": [s.as_dict() for s in self.skips[:SAMPLE_LIMIT]],
            "changes": [change.as_dict() for change in self.changes],
            "ambiguous": [a.as_dict() for a in self.ambiguous],
            "skips": [skip.as_dict() for skip in self.skips],
        }


def _tenant_clause(model: Any, project: Project) -> Any:
    if project.tenant_id is None:
        return col(model.tenant_id).is_(None)
    return col(model.tenant_id) == project.tenant_id


def gather_subtypes(
    session: Session, project: Project, parent_type: str
) -> tuple[list[SubtypeCandidate], list[SubtypeCandidate]]:
    """Return ``(live, deprecated)`` subtype candidates under ``parent_type``.

    Walks the ``parent_type`` DAG breadth-first from the given parent, recording
    each descendant's depth (direct children = 1). Cycles are guarded by name.
    Live (non-deprecated) rows are the classification targets; deprecated rows
    are returned separately so an entity that matches only a deprecated subtype
    can be reported as a skip rather than silently ignored.
    """

    stmt = (
        select(EntityTypeDefinition)
        .where(col(EntityTypeDefinition.project_id) == project.id)
        .where(_tenant_clause(EntityTypeDefinition, project))
    )
    children_by_parent: dict[str | None, list[EntityTypeDefinition]] = defaultdict(list)
    for row in session.scalars(stmt):
        children_by_parent[row.parent_type].append(row)

    live: list[SubtypeCandidate] = []
    deprecated: list[SubtypeCandidate] = []
    seen: set[str] = set()
    queue: deque[tuple[EntityTypeDefinition, int]] = deque(
        (child, 1) for child in children_by_parent.get(parent_type, [])
    )
    while queue:
        row, depth = queue.popleft()
        if row.name in seen:
            continue
        seen.add(row.name)
        candidate = SubtypeCandidate(
            name=row.name,
            display_name=row.display_name,
            description=row.description,
            aliases=tuple(row.type_aliases or []),
            depth=depth,
        )
        (deprecated if row.deprecated_at is not None else live).append(candidate)
        for child in children_by_parent.get(row.name, []):
            queue.append((child, depth + 1))
    return live, deprecated


def _scan_by_types(session: Session, project: Project, entity_types: set[str]) -> list[Entity]:
    if not entity_types:
        return []
    stmt = (
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(_tenant_clause(Entity, project))
        .where(col(Entity.entity_type).in_(sorted(entity_types)))
        .where(col(Entity.archived_at).is_(None))
        .where(main_owned_clause(Entity))
    )
    return list(session.scalars(stmt))


def _scan_stamped(session: Session, project: Project, parent_type: str) -> list[Entity]:
    stmt = (
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(_tenant_clause(Entity, project))
        .where(col(Entity.archived_at).is_(None))
        .where(main_owned_clause(Entity))
        .where(col(Entity.properties)[KEY_RECLASSIFIED_BY].astext == RECLASSIFY_MARKER)
        .where(col(Entity.properties)[KEY_RECLASSIFIED_PARENT].astext == parent_type)
    )
    return list(session.scalars(stmt))


def build_forward_plan(
    session: Session,
    project: Project,
    parent_type: str,
    *,
    embedding: TypeEmbeddingContext | None = None,
) -> ReclassifyPlan:
    """Classify every in-scope entity; bucket into changes / ambiguous / skips / stays."""

    live, deprecated = gather_subtypes(session, project, parent_type)
    live_names = [c.name for c in live]
    deprecated_names = [c.name for c in deprecated]
    plan = ReclassifyPlan(
        project_id=str(project.id),
        parent_type=parent_type,
        direction="forward",
        applied=False,
        live_subtypes=sorted(live_names),
        deprecated_subtypes=sorted(deprecated_names),
    )
    source_types = {parent_type, *live_names, *deprecated_names}

    for entity in _scan_by_types(session, project, source_types):
        current = entity.entity_type
        plan.scanned[current] = plan.scanned.get(current, 0) + 1
        result = classify_entity(entity.canonical_name, live, embedding=embedding)

        if result.outcome == OUTCOME_CLASSIFIED:
            if result.subtype == current:
                plan.already_correct += 1
                continue
            plan.changes.append(
                Change(
                    entity_id=str(entity.id),
                    name=entity.canonical_name,
                    from_type=current,
                    to_type=result.subtype or "",
                    signal=result.signal,
                )
            )
            continue

        if result.outcome == OUTCOME_AMBIGUOUS:
            plan.ambiguous.append(
                Ambiguous(
                    entity_id=str(entity.id),
                    name=entity.canonical_name,
                    from_type=current,
                    between=result.ambiguous_between,
                )
            )
            continue

        # Stayed over LIVE subtypes: does the name match only a DEPRECATED
        # subtype (exact tier only)? If so it is a skip+warn, not a silent stay.
        if deprecated:
            dep = classify_entity(entity.canonical_name, deprecated, embedding=None)
            if dep.outcome == OUTCOME_CLASSIFIED and dep.subtype != current:
                plan.skips.append(
                    Skip(
                        entity_id=str(entity.id),
                        name=entity.canonical_name,
                        from_type=current,
                        would_be_type=dep.subtype or "",
                        reason="target subtype is deprecated; left unchanged",
                    )
                )
                continue
            if dep.outcome == OUTCOME_AMBIGUOUS:
                plan.skips.append(
                    Skip(
                        entity_id=str(entity.id),
                        name=entity.canonical_name,
                        from_type=current,
                        would_be_type="|".join(dep.ambiguous_between),
                        reason="matches only deprecated subtypes (ambiguous); left unchanged",
                    )
                )
                continue

        plan.stayed[current] = plan.stayed.get(current, 0) + 1
    return plan


def build_down_plan(session: Session, project: Project, parent_type: str) -> ReclassifyPlan:
    """Plan reverting every marker-stamped entity for ``parent_type`` to its prior type."""

    plan = ReclassifyPlan(
        project_id=str(project.id),
        parent_type=parent_type,
        direction="down",
        applied=False,
    )
    for entity in _scan_stamped(session, project, parent_type):
        properties = entity.properties or {}
        prior = properties.get(KEY_RECLASSIFIED_FROM)
        if not isinstance(prior, str) or not prior:
            plan.skips.append(
                Skip(
                    entity_id=str(entity.id),
                    name=entity.canonical_name,
                    from_type=entity.entity_type,
                    would_be_type="",
                    reason="marker present but no recorded prior type; left untouched",
                )
            )
            continue
        plan.changes.append(
            Change(
                entity_id=str(entity.id),
                name=entity.canonical_name,
                from_type=entity.entity_type,
                to_type=prior,
                signal=None,
            )
        )
    return plan


def _apply_forward(
    session: Session, project: Project, parent_type: str, plan: ReclassifyPlan
) -> None:
    source_types = {parent_type, *plan.live_subtypes, *plan.deprecated_subtypes}
    by_id = {str(e.id): e for e in _scan_by_types(session, project, source_types)}
    stamped_at = utcnow().isoformat()
    reclassified: list[Entity] = []
    for change in plan.changes:
        entity = by_id[change.entity_id]
        new_props = dict(entity.properties or {})
        new_props[KEY_RECLASSIFIED_BY] = RECLASSIFY_MARKER
        new_props[KEY_RECLASSIFIED_FROM] = change.from_type
        new_props[KEY_RECLASSIFIED_SIGNAL] = change.signal
        new_props[KEY_RECLASSIFIED_PARENT] = parent_type
        new_props[KEY_RECLASSIFIED_AT] = stamped_at
        entity.properties = new_props  # reassign so the JSONB change is tracked
        entity.entity_type = change.to_type
        reclassified.append(entity)
    session.flush()
    _replace_reclassified(session, project, reclassified)


def _apply_down(session: Session, project: Project, parent_type: str, plan: ReclassifyPlan) -> None:
    by_id = {str(e.id): e for e in _scan_stamped(session, project, parent_type)}
    reclassified: list[Entity] = []
    for change in plan.changes:
        entity = by_id[change.entity_id]
        new_props = {k: v for k, v in (entity.properties or {}).items() if k not in MARKER_KEYS}
        entity.properties = new_props
        entity.entity_type = change.to_type
        reclassified.append(entity)
    session.flush()
    _replace_reclassified(session, project, reclassified)


def _replace_reclassified(session: Session, project: Project, entities: list[Entity]) -> None:
    """Re-resolve geographic placement for every entity whose type moved.

    Reclassification rewrites ``entity_type`` in bulk without going through
    ``sync_entity_property_values``, so it is the one path that can move ten
    thousand entities INTO a geo-bound type (which then never appear on the
    map) or OUT of one (which then keep rendering under a type they no longer
    have). ``sync_geo_positions_for_entities`` covers both directions: it
    places under the new type's binding, and deletes the row when the new type
    is unbound.
    """

    if not entities:
        return
    bindings = geo_bindings_for_project(session, project_id=project.id, tenant_id=project.tenant_id)
    if not bindings:
        return
    for offset in range(0, len(entities), _GEO_REPLACE_CHUNK):
        chunk = entities[offset : offset + _GEO_REPLACE_CHUNK]
        sync_geo_positions_for_entities(session, chunk, bindings_by_type=bindings)
        session.flush()


def reclassify(
    session: Session,
    project: Project,
    parent_type: str,
    *,
    down: bool = False,
    apply: bool = False,
    embedding: TypeEmbeddingContext | None = None,
) -> ReclassifyPlan:
    """Compute (and optionally apply) the reclassification plan.

    ``apply=False`` is a pure read. ``apply=True`` executes the plan in the
    caller's transaction (the CLI commits once, atomically).
    """

    if down:
        plan = build_down_plan(session, project, parent_type)
    else:
        plan = build_forward_plan(session, project, parent_type, embedding=embedding)
    if apply:
        if down:
            _apply_down(session, project, parent_type, plan)
        else:
            _apply_forward(session, project, parent_type, plan)
        plan.applied = True
    return plan


__all__ = [
    "KEY_RECLASSIFIED_AT",
    "KEY_RECLASSIFIED_BY",
    "KEY_RECLASSIFIED_FROM",
    "KEY_RECLASSIFIED_PARENT",
    "KEY_RECLASSIFIED_SIGNAL",
    "MARKER_KEYS",
    "RECLASSIFY_MARKER",
    "Ambiguous",
    "Change",
    "ReclassifyPlan",
    "Skip",
    "build_down_plan",
    "build_forward_plan",
    "gather_subtypes",
    "reclassify",
]
