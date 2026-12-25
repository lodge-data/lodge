"""Human cannot-links a merge would break, and the explicit decision to override them.

A person's cannot-link (a protected rejection that was not ``auto_applied``)
keeps two entities apart until another person decides otherwise. A merge is
checked against every such decision whose endpoints, followed to their current
survivors, both land in the merge: the selected pair itself, two duplicates of
one batch, or an entity already folded into a selected one.

Following an endpoint uses the active revision's memberships (from the shared
edge query the resolution run reads) and, for an endpoint a physical merge
deleted, the merge history from the retired id to its keeper.

Only a person may override, and only by naming each decision. Agents and API
keys never construct a :class:`CannotLinkOverride`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_SUPERSEDED,
    EntityMergeHistory,
    EntityResolutionDecision,
)
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.identity_resolution.candidates.component_graph_constraints import (
    CannotLinkEdge,
    protected_cannot_link_edges,
)
from backend.modules.ontology.resolution.decision_errors import (
    InvalidResolutionDecisionError,
)
from backend.modules.project_branches.scope_refusals import cross_scope_write_detail

PROTECTED_CANNOT_LINK_CODE = "protected_cannot_link"
#: Bound on the legacy physical retired->keeper chain; a longer one is a cycle.
_MAX_MERGE_HOPS = 64


@dataclass(frozen=True)
class CannotLinkOverride:
    """A person's explicit decision to merge across the named cannot-links."""

    actor_id: uuid.UUID
    decision_ids: frozenset[uuid.UUID]
    note: str | None = None


@dataclass(frozen=True)
class CannotLinkConflict:
    decision: EntityResolutionDecision
    #: The selected entities the decision's endpoints resolve to.
    entity_ids: tuple[uuid.UUID, uuid.UUID]

    def as_dict(self) -> dict[str, Any]:
        decision = self.decision
        return {
            "decision_id": str(decision.id),
            "pair_key": decision.pair_key,
            "entity_ids": [str(entity_id) for entity_id in self.entity_ids],
            "entity_names": [
                _snapshot_name(decision.source_entity_snapshot),
                _snapshot_name(decision.candidate_entity_snapshot),
            ],
            "decided_by": str(decision.decided_by) if decision.decided_by else None,
            "decided_via": decision.decided_via,
            "decided_at": _iso(decision.decided_at),
            "decision_note": decision.decision_note,
        }


class ProtectedCannotLinkError(InvalidResolutionDecisionError):
    """The merge would undo human cannot-links that were not explicitly overridden."""

    def __init__(self, conflicts: list[CannotLinkConflict]) -> None:
        self.conflicts = conflicts
        ids = ", ".join(str(conflict.decision.id) for conflict in conflicts)
        super().__init__(
            f"merge blocked by {len(conflicts)} human cannot-link decision(s) "
            f"({ids}). Only a person can override them, by naming each decision."
        )

    def detail(self) -> dict[str, Any]:
        return {
            "code": PROTECTED_CANNOT_LINK_CODE,
            "message": str(self),
            "conflicts": [conflict.as_dict() for conflict in self.conflicts],
        }


def merge_conflicts(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type_name: str,
    entity_ids: set[uuid.UUID],
) -> list[CannotLinkConflict]:
    """Every human cannot-link whose endpoints both resolve into ``entity_ids``."""

    revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    edges = protected_cannot_link_edges(
        session,
        revision_id=revision_id,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type_name=entity_type_name,
    )
    deleted_ids = {
        endpoint_id
        for edge in edges
        if edge.canonical_source_entity_id is None or edge.canonical_candidate_entity_id is None
        for endpoint_id in _pair_ids(edge.pair_key)
    }
    keepers = _physical_keepers(session, project_id=project_id, retired_ids=deleted_ids)
    if revision_id is not None and keepers:
        # A keeper can itself have been merged into a survivor by a revision.
        survivors = survivor_ids(
            session, project_id=project_id, entity_ids=keepers.values(), revision_id=revision_id
        )
        keepers = {retired: survivors.get(keeper, keeper) for retired, keeper in keepers.items()}
    blocked: dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID]] = {}
    for edge in edges:
        endpoints = _edge_survivors(edge, keepers)
        if endpoints is None:
            continue
        left, right = endpoints
        if left != right and left in entity_ids and right in entity_ids:
            blocked[edge.decision_id] = (left, right)
    if not blocked:
        return []
    decisions = session.exec(
        select(EntityResolutionDecision)
        .where(col(EntityResolutionDecision.id).in_(list(blocked)))
        .execution_options(include_all_project_branches=True)
    ).all()
    return sorted(
        (CannotLinkConflict(decision, blocked[decision.id]) for decision in decisions),
        key=lambda conflict: str(conflict.decision.id),
    )


def require_overridden(
    conflicts: list[CannotLinkConflict], override: CannotLinkOverride | None
) -> None:
    """Raise naming every conflict ``override`` does not cover."""

    named = override.decision_ids if override is not None else frozenset()
    missing = [conflict for conflict in conflicts if conflict.decision.id not in named]
    if missing:
        raise ProtectedCannotLinkError(missing)
    for conflict in conflicts:
        detail = cross_scope_write_detail(
            conflict.decision, noun="cannot-link decision", action="override it"
        )
        if detail is not None:
            raise InvalidResolutionDecisionError(detail)


def require_named_conflicts(
    conflicts: list[CannotLinkConflict], override: CannotLinkOverride | None
) -> None:
    """Refuse an override naming a decision this merge does not cross."""

    if override is None:
        return
    unrelated = override.decision_ids - {conflict.decision.id for conflict in conflicts}
    if unrelated:
        names = ", ".join(sorted(str(decision_id) for decision_id in unrelated))
        raise InvalidResolutionDecisionError(
            f"override names decision(s) that do not keep these entities apart: {names}"
        )


def record_override(
    session: Session,
    conflict: CannotLinkConflict,
    *,
    override: CannotLinkOverride,
    keeper_entity_id: uuid.UUID,
    duplicate_entity_id: uuid.UUID,
    supersede: bool,
) -> None:
    """Audit one overridden cannot-link; ``supersede`` retires it.

    The merged pair's own decision is not superseded: the manual merge reuses
    that row as its accepted decision. A cannot-link between other members of
    the merged component no longer describes the graph, so it is superseded by
    the overriding person with the reason kept on the row.
    """

    decision = conflict.decision
    prior = {
        "status": decision.status,
        "decided_by": str(decision.decided_by) if decision.decided_by else None,
        "decided_via": decision.decided_via,
        "decided_at": _iso(decision.decided_at),
        "decision_note": decision.decision_note,
    }
    if supersede:
        reason = (
            f"Cannot-link overridden by a manual merge of {duplicate_entity_id} "
            f"into {keeper_entity_id}."
        )
        decision.status = RESOLUTION_DECISION_SUPERSEDED
        decision.decided_by = override.actor_id
        decision.decided_via = None
        decision.decided_at = utcnow()
        decision.decision_note = f"{reason} {override.note}" if override.note else reason
        session.add(decision)
        session.flush()
    publish_and_persist(
        session,
        build_domain_event(
            tenant_id=decision.tenant_id,
            actor_id=override.actor_id,
            verb="entity.resolution.decision.cannot_link_overridden",
            asset_kind="entity_resolution_decision",
            asset_id=decision.id,
            project_id=decision.project_id,
            payload={
                "decision_id": str(decision.id),
                "pair_key": decision.pair_key,
                "overridden_by": str(override.actor_id),
                "override_note": override.note,
                "keeper_entity_id": str(keeper_entity_id),
                "duplicate_entity_id": str(duplicate_entity_id),
                "blocked_entity_ids": [str(entity_id) for entity_id in conflict.entity_ids],
                "superseded": supersede,
                "prior": prior,
            },
        ),
    )


def _physical_keepers(
    session: Session, *, project_id: uuid.UUID, retired_ids: set[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Retired id -> the live keeper its physical merges ended in."""

    step: dict[uuid.UUID, uuid.UUID] = {}
    frontier = set(retired_ids)
    for _ in range(_MAX_MERGE_HOPS):
        if not frontier:
            break
        rows = session.exec(
            select(EntityMergeHistory.retired_entity_id, EntityMergeHistory.keeper_entity_id)
            .where(col(EntityMergeHistory.project_id) == project_id)
            .where(col(EntityMergeHistory.retired_entity_id).in_(list(frontier)))
            .where(col(EntityMergeHistory.keeper_entity_id).is_not(None))
            .order_by(col(EntityMergeHistory.merged_at).asc())
        ).all()
        found = {retired: keeper for retired, keeper in rows if keeper is not None}
        step.update(found)
        frontier = {keeper for keeper in found.values() if keeper not in step}
    resolved: dict[uuid.UUID, uuid.UUID] = {}
    for retired_id in retired_ids:
        current, seen = retired_id, {retired_id}
        while current in step and step[current] not in seen:
            current = step[current]
            seen.add(current)
        resolved[retired_id] = current
    return resolved


def _edge_survivors(
    edge: CannotLinkEdge, keepers: dict[uuid.UUID, uuid.UUID]
) -> tuple[uuid.UUID, uuid.UUID] | None:
    """Both endpoints' survivors; a deleted endpoint follows its physical keeper."""

    source = edge.canonical_source_entity_id
    candidate = edge.canonical_candidate_entity_id
    if source is not None and candidate is not None:
        return source, candidate
    pair_ids = _pair_ids(edge.pair_key)
    if len(pair_ids) != 2:
        return None
    live = {edge.source_entity_id: source, edge.candidate_entity_id: candidate}
    left, right = (live.get(pair_id) or keepers.get(pair_id, pair_id) for pair_id in pair_ids)
    return left, right


def _pair_ids(pair_key: str) -> list[uuid.UUID]:
    try:
        return [uuid.UUID(part) for part in pair_key.split(":")]
    except ValueError:
        return []


def _snapshot_name(snapshot: dict[str, Any] | None) -> str | None:
    if not snapshot:
        return None
    name = snapshot.get("canonical_name")
    return str(name) if name else None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


__all__ = [
    "PROTECTED_CANNOT_LINK_CODE",
    "CannotLinkConflict",
    "CannotLinkOverride",
    "ProtectedCannotLinkError",
    "merge_conflicts",
    "record_override",
    "require_named_conflicts",
    "require_overridden",
]
