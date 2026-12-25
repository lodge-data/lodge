"""Pure candidate grouping and persisted revision cluster reads."""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Sequence
from typing import Any

from sqlmodel import col, select

from backend.api.admin_entity.resolution_run_reads import EntityResolutionClusterRead
from backend.models.knowledge.identity_resolution import (
    EntityGraphRevisionMembership,
    EntityResolutionCandidate,
    EntityResolutionRun,
)


def _candidate_clusters(
    candidates: Sequence[EntityResolutionCandidate],
) -> list[EntityResolutionClusterRead]:
    parent: dict[uuid.UUID, uuid.UUID] = {}

    def find(entity_id: uuid.UUID) -> uuid.UUID:
        parent.setdefault(entity_id, entity_id)
        while parent[entity_id] != entity_id:
            parent[entity_id] = parent[parent[entity_id]]
            entity_id = parent[entity_id]
        return entity_id

    def union(left: uuid.UUID, right: uuid.UUID) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    merge_candidates = [
        candidate
        for candidate in candidates
        if candidate.action == "auto_merge"
        and candidate.source_entity_id is not None
        and candidate.candidate_entity_id is not None
    ]
    for candidate in merge_candidates:
        if candidate.source_entity_id is None or candidate.candidate_entity_id is None:
            continue
        union(candidate.source_entity_id, candidate.candidate_entity_id)

    grouped: dict[uuid.UUID, list[EntityResolutionCandidate]] = {}
    for candidate in merge_candidates:
        if candidate.source_entity_id is None:
            continue
        grouped.setdefault(find(candidate.source_entity_id), []).append(candidate)

    clusters: list[EntityResolutionClusterRead] = []
    for root, rows in grouped.items():
        member_ids = {
            entity_id
            for row in rows
            for entity_id in (row.source_entity_id, row.candidate_entity_id)
            if entity_id is not None
        }
        action_counts = Counter(row.action for row in rows)
        scores = [float(row.score or 0.0) for row in rows]
        clusters.append(
            EntityResolutionClusterRead(
                cluster_key=str(root),
                canonical_entity_id=root,
                member_entity_ids=sorted(member_ids, key=str),
                action_counts=dict(action_counts),
                min_score=min(scores) if scores else 0.0,
                max_score=max(scores) if scores else 0.0,
            )
        )
    return sorted(
        clusters,
        key=lambda cluster: (-len(cluster.member_entity_ids), cluster.cluster_key),
    )


def _revision_membership_clusters(
    session: Any,
    run: EntityResolutionRun,
) -> list[EntityResolutionClusterRead]:
    revision_id = (run.metadata_json or {}).get("graph_revision_id")
    if not revision_id:
        return []
    stmt = (
        select(EntityGraphRevisionMembership)
        .where(col(EntityGraphRevisionMembership.project_id) == run.project_id)
        .where(col(EntityGraphRevisionMembership.revision_id) == uuid.UUID(str(revision_id)))
        .where(col(EntityGraphRevisionMembership.membership_status) == "merged")
        .where(col(EntityGraphRevisionMembership.canonical_entity_id).is_not(None))
        .order_by(
            col(EntityGraphRevisionMembership.canonical_entity_id),
            col(EntityGraphRevisionMembership.member_entity_id),
        )
    )
    if run.tenant_id is None:
        stmt = stmt.where(col(EntityGraphRevisionMembership.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityGraphRevisionMembership.tenant_id) == run.tenant_id)
    rows = session.exec(stmt).all()
    grouped: dict[uuid.UUID, set[uuid.UUID]] = {}
    for row in rows:
        if row.canonical_entity_id is None:
            continue
        grouped.setdefault(row.canonical_entity_id, {row.canonical_entity_id}).add(
            row.member_entity_id
        )
    return sorted(
        [
            EntityResolutionClusterRead(
                cluster_key=str(canonical_id),
                canonical_entity_id=canonical_id,
                member_entity_ids=sorted(member_ids, key=str),
                action_counts={"auto_merge": max(0, len(member_ids) - 1)},
                min_score=1.0,
                max_score=1.0,
            )
            for canonical_id, member_ids in grouped.items()
        ],
        key=lambda cluster: (-len(cluster.member_entity_ids), cluster.cluster_key),
    )
