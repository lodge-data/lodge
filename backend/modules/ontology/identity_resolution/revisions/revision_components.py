"""In-memory component helpers for entity graph revision compilation."""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.modules.ontology.identity_resolution.revisions.survivor_ranking import (
    survivor_rank_key,
)
from backend.modules.ontology.identity_resolution.type_scope import same_or_descendant_type


@dataclass(frozen=True)
class _ResolutionEdge:
    decision_id: uuid.UUID | None
    left_entity_id: uuid.UUID
    right_entity_id: uuid.UUID
    left_snapshot: dict[str, Any]
    right_snapshot: dict[str, Any]
    # A reviewed decision applied in this revision named ``left_entity_id`` as
    # the survivor. That choice outranks every inferred election.
    keeper_chosen: bool = False


@dataclass(frozen=True)
class _MemberEvidence:
    rank: int
    decision_id: uuid.UUID | None
    snapshot: dict[str, Any]


@dataclass(frozen=True)
class _EntityCanonicalRank:
    type_depth: int
    mention_count: int
    source_document_count: int
    created_at: datetime
    entity_id: uuid.UUID
    entity_type: str


class _UnionFind:
    def __init__(self) -> None:
        self._parent: dict[uuid.UUID, uuid.UUID] = {}
        self._rank: dict[uuid.UUID, int] = {}

    def add(self, entity_id: uuid.UUID) -> None:
        if entity_id not in self._parent:
            self._parent[entity_id] = entity_id
            self._rank[entity_id] = 0

    def find(self, entity_id: uuid.UUID) -> uuid.UUID:
        parent = self._parent[entity_id]
        if parent != entity_id:
            parent = self.find(parent)
            self._parent[entity_id] = parent
        return parent

    def union(self, left: uuid.UUID, right: uuid.UUID) -> None:
        self.add(left)
        self.add(right)
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root == right_root:
            return
        left_rank = self._rank[left_root]
        right_rank = self._rank[right_root]
        if left_rank < right_rank:
            self._parent[left_root] = right_root
        elif left_rank > right_rank:
            self._parent[right_root] = left_root
        else:
            self._parent[right_root] = left_root
            self._rank[left_root] = left_rank + 1

    def components(self) -> dict[uuid.UUID, list[uuid.UUID]]:
        grouped: dict[uuid.UUID, list[uuid.UUID]] = {}
        for entity_id in self._parent:
            root = self.find(entity_id)
            grouped.setdefault(root, []).append(entity_id)
        return grouped


def _membership_rows_for_components(
    *,
    revision: EntityGraphRevision,
    timestamp: datetime,
    components: Any,
    ranks_by_entity_id: dict[uuid.UUID, _EntityCanonicalRank],
    evidence_by_member: dict[uuid.UUID, _MemberEvidence],
    relationship_requirements_by_entity_id: Mapping[uuid.UUID, Mapping[str, int]],
    parent_by_type: Mapping[str, str | None],
    parent_canonical_ids: set[uuid.UUID] | None = None,
    parent_canonical_by_member: Mapping[uuid.UUID, uuid.UUID] | None = None,
    excluded_entity_ids: set[uuid.UUID] | None = None,
    chosen_keeper_ids: set[uuid.UUID] | None = None,
) -> list[dict[str, Any]]:
    # Overlay revisions inherit parent memberships. Re-electing a new
    # canonical rewrites already-published members and remaps live
    # relationship endpoints onto an entity the integrity snapshot may not
    # contain. Keep a parent canonical that is still live in the component, and
    # write only memberships that differ from the parent.
    parent_canonical_by_member = parent_canonical_by_member or {}
    rows: list[dict[str, Any]] = []
    for component in components:
        canonical_id = _canonical_entity_id(
            list(component),
            ranks_by_entity_id=ranks_by_entity_id,
            relationship_requirements_by_entity_id=relationship_requirements_by_entity_id,
            parent_by_type=parent_by_type,
            preferred_entity_ids=parent_canonical_ids,
            excluded_entity_ids=excluded_entity_ids,
            chosen_keeper_ids=chosen_keeper_ids,
        )
        for member_id in component:
            parent_canonical_id = parent_canonical_by_member.get(member_id)
            if parent_canonical_id == canonical_id:
                continue
            # A chosen keeper can elect a member of the parent's cluster. Its
            # inherited row still points at the old canonical, so the child
            # writes a self override, or the member would resolve to the
            # entity it now holds.
            if member_id == canonical_id and parent_canonical_id is None:
                continue
            evidence = evidence_by_member.get(member_id)
            # An empty snapshot is filled from the member's entity row by
            # ``fill_member_entity_snapshots`` after the rows are written.
            snapshot = evidence.snapshot if evidence and evidence.snapshot else {}
            rows.append(
                {
                    "tenant_id": revision.tenant_id,
                    "created_at": timestamp,
                    "updated_at": timestamp,
                    "project_id": revision.project_id,
                    "revision_id": revision.id,
                    "canonical_entity_id": canonical_id,
                    "member_entity_id": member_id,
                    "membership_status": "merged",
                    "source_decision_id": evidence.decision_id if evidence else None,
                    "entity_snapshot": snapshot,
                }
            )
    return rows


def _canonical_entity_id(
    component: list[uuid.UUID],
    *,
    ranks_by_entity_id: dict[uuid.UUID, _EntityCanonicalRank],
    relationship_requirements_by_entity_id: Mapping[uuid.UUID, Mapping[str, int]] | None = None,
    parent_by_type: Mapping[str, str | None] | None = None,
    preferred_entity_ids: set[uuid.UUID] | None = None,
    excluded_entity_ids: set[uuid.UUID] | None = None,
    chosen_keeper_ids: set[uuid.UUID] | None = None,
) -> uuid.UUID:
    hidden_ids = excluded_entity_ids or set()
    candidate_ids = [entity_id for entity_id in component if entity_id not in hidden_ids]
    # Only ranked ids are live entity rows; an unranked id may have been
    # deleted by the merge this revision records, and electing it violates
    # the membership canonical foreign key.
    ranked_component_ids = [entity_id for entity_id in component if entity_id in ranks_by_entity_id]
    if ranked_component_ids and not any(
        entity_id in ranks_by_entity_id for entity_id in candidate_ids
    ):
        candidate_ids = ranked_component_ids
    if not candidate_ids:
        candidate_ids = list(component)
    # A survivor changes only through an explicit decision. Narrowing runs in
    # order: a keeper a person chose that is also a recorded survivor (the
    # decision restates the survivor, or a replay carries both an old and a
    # newer choice), then any keeper a person chose, then the recorded
    # survivors. What is left is ranked, and ranking reads mutable counts, so
    # it must only ever decide a cluster with no recorded survivor.
    chosen_ids = {
        entity_id
        for entity_id in candidate_ids
        if entity_id in (chosen_keeper_ids or set()) and entity_id in ranks_by_entity_id
    }
    preferred_ids = {
        entity_id
        for entity_id in candidate_ids
        if entity_id in (preferred_entity_ids or set()) and entity_id in ranks_by_entity_id
    }
    if chosen_ids & preferred_ids:
        candidate_ids = [
            entity_id for entity_id in candidate_ids if entity_id in chosen_ids & preferred_ids
        ]
    elif chosen_ids:
        candidate_ids = [entity_id for entity_id in candidate_ids if entity_id in chosen_ids]
    elif preferred_ids:
        candidate_ids = [entity_id for entity_id in candidate_ids if entity_id in preferred_ids]
    ranked = [
        ranks_by_entity_id[entity_id]
        for entity_id in candidate_ids
        if entity_id in ranks_by_entity_id
    ]
    if not ranked:
        return min(candidate_ids or component, key=str)
    requirements: Counter[str] = Counter()
    for entity_id in component:
        requirements.update((relationship_requirements_by_entity_id or {}).get(entity_id, {}))
    relationship_penalties = {
        rank.entity_id: _incompatible_relationship_requirement_count(
            rank,
            requirements=requirements,
            parent_by_type=parent_by_type or {},
        )
        for rank in ranked
    }
    return min(
        ranked,
        key=lambda rank: survivor_rank_key(
            relationship_penalty=relationship_penalties[rank.entity_id],
            type_depth=rank.type_depth,
            mention_count=rank.mention_count,
            source_document_count=rank.source_document_count,
            created_at=rank.created_at,
            entity_id=rank.entity_id,
        ),
    ).entity_id


def _incompatible_relationship_requirement_count(
    rank: _EntityCanonicalRank,
    *,
    requirements: Mapping[str, int],
    parent_by_type: Mapping[str, str | None],
) -> int:
    if not requirements:
        return 0
    entity_type = rank.entity_type
    return sum(
        count
        for required_type, count in requirements.items()
        if not same_or_descendant_type(entity_type, required_type, parent_by_type=parent_by_type)
    )


def _store_evidence(
    evidence_by_member: dict[uuid.UUID, _MemberEvidence],
    *,
    member_entity_id: uuid.UUID,
    evidence: _MemberEvidence,
) -> None:
    existing = evidence_by_member.get(member_entity_id)
    if existing is None or _evidence_sort_key(evidence) < _evidence_sort_key(existing):
        evidence_by_member[member_entity_id] = evidence


def _evidence_sort_key(evidence: _MemberEvidence) -> tuple[int, str]:
    return (evidence.rank, str(evidence.decision_id or ""))


def _edge_entity_ids(edges: list[_ResolutionEdge]) -> set[uuid.UUID]:
    return {
        entity_id for edge in edges for entity_id in (edge.left_entity_id, edge.right_entity_id)
    }


def _chunks[T](values: list[T], size: int) -> list[list[T]]:
    return [values[index : index + size] for index in range(0, len(values), size)]
