"""Connected-component review packages for identity-resolution adjudication.

Pair scorers emit review edges. For large review bands, operators and LLM
judges need one package per connected review component so a single answer can
settle many redundant pair decisions.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Iterable

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
)
from backend.models.knowledge.identity_resolution_constants import (
    CROSS_PROJECT_LINK_SOURCE_KIND,
)
from backend.modules.ontology.identity_resolution.boundary_packages import (
    _canonical_ids_by_member,
    apply_comparable_type_filter,
)
from backend.modules.ontology.read_models.revision import (
    active_entity_graph_revision_id_for_project,
)


@dataclass(frozen=True)
class ComponentPackageBuildResult:
    packages: list[dict[str, Any]]
    stats: dict[str, int]


def build_review_component_packages(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    entity_type_name: str | None = None,
    run_id: uuid.UUID | None = None,
    limit: int | None = None,
    max_pairs_per_component: int = 12,
) -> ComponentPackageBuildResult:
    """Load review candidates and group them into connected components."""

    stmt = (
        select(EntityResolutionCandidate)
        .join(
            EntityResolutionDecision,
            col(EntityResolutionCandidate.decision_id) == col(EntityResolutionDecision.id),
        )
        .where(col(EntityResolutionCandidate.tenant_id) == tenant_id)
        .where(col(EntityResolutionCandidate.project_id) == project_id)
        .where(col(EntityResolutionDecision.tenant_id) == tenant_id)
        .where(col(EntityResolutionDecision.project_id) == project_id)
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_PROPOSED)
        .where(col(EntityResolutionCandidate.action) == RESOLUTION_CANDIDATE_REVIEW)
        # A cross-project match is linked in the review queue, never judged into a merge.
        .where(col(EntityResolutionCandidate.source_kind) != CROSS_PROJECT_LINK_SOURCE_KIND)
        .order_by(col(EntityResolutionCandidate.score).desc())
    )
    if entity_type_name is not None:
        stmt = apply_comparable_type_filter(
            stmt,
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=entity_type_name,
        )
    if run_id is not None:
        stmt = stmt.where(col(EntityResolutionCandidate.run_id) == run_id)
    if limit is not None:
        stmt = stmt.limit(limit)

    candidates = list(session.exec(stmt))
    member_ids = {
        entity_id
        for candidate in candidates
        for entity_id in (candidate.source_entity_id, candidate.candidate_entity_id)
        if entity_id is not None
    }
    active_revision_id = active_entity_graph_revision_id_for_project(
        session,
        project_id=project_id,
    )
    canonical_ids_by_member = _canonical_ids_by_member(
        session,
        active_revision_id=active_revision_id,
        member_ids=member_ids,
    )
    canonical_ids = {canonical_ids_by_member.get(member_id, member_id) for member_id in member_ids}
    return review_component_packages_from_candidates(
        candidates,
        canonical_entity_ids_by_member=canonical_ids_by_member,
        entity_summaries_by_id=_entity_summaries_by_id(session, canonical_ids),
        max_pairs_per_component=max_pairs_per_component,
    )


def review_component_packages_from_candidates(
    candidates: Iterable[EntityResolutionCandidate],
    *,
    canonical_entity_ids_by_member: dict[uuid.UUID, uuid.UUID] | None = None,
    entity_summaries_by_id: dict[uuid.UUID, dict[str, Any]] | None = None,
    max_pairs_per_component: int = 12,
) -> ComponentPackageBuildResult:
    """Group pair-level review candidates into graph component packages."""

    canonical_entity_ids_by_member = canonical_entity_ids_by_member or {}
    entity_summaries_by_id = entity_summaries_by_id or {}
    stats = {
        "considered": 0,
        "packaged_pairs": 0,
        "package_count": 0,
        "singleton_package_count": 0,
        "multi_pair_package_count": 0,
        "largest_entity_count": 0,
        "largest_pair_count": 0,
        "skipped_missing_entity_id": 0,
        "skipped_missing_summary": 0,
        "skipped_non_review": 0,
        "skipped_same_component": 0,
    }
    enriched: list[tuple[EntityResolutionCandidate, uuid.UUID, uuid.UUID]] = []
    components = _UnionFind()

    for candidate in candidates:
        stats["considered"] += 1
        if candidate.action != RESOLUTION_CANDIDATE_REVIEW:
            stats["skipped_non_review"] += 1
            continue
        if candidate.source_entity_id is None or candidate.candidate_entity_id is None:
            stats["skipped_missing_entity_id"] += 1
            continue

        source_canonical_id = canonical_entity_ids_by_member.get(
            candidate.source_entity_id,
            candidate.source_entity_id,
        )
        candidate_canonical_id = canonical_entity_ids_by_member.get(
            candidate.candidate_entity_id,
            candidate.candidate_entity_id,
        )
        if source_canonical_id == candidate_canonical_id:
            stats["skipped_same_component"] += 1
            continue

        # Union on canonical id alone, not (type, id): two same-family
        # candidates typed differently that share a component collapse into one
        # review component. Cross-family candidates never share an entity (an
        # entity has one type), so they stay in separate components.
        components.union(source_canonical_id, candidate_canonical_id)
        enriched.append((candidate, source_canonical_id, candidate_canonical_id))
        stats["packaged_pairs"] += 1

    grouped: dict[
        uuid.UUID,
        list[tuple[EntityResolutionCandidate, uuid.UUID, uuid.UUID]],
    ] = defaultdict(list)
    for candidate, source_canonical_id, candidate_canonical_id in enriched:
        grouped[components.find(source_canonical_id)].append(
            (candidate, source_canonical_id, candidate_canonical_id)
        )

    packages = [
        _component_package(
            rows,
            entity_summaries_by_id=entity_summaries_by_id,
            max_pairs_per_component=max_pairs_per_component,
            stats=stats,
        )
        for rows in grouped.values()
    ]
    packages.sort(
        key=lambda package: (
            -package["pair_count"],
            -package["max_score"],
            package["cluster_key"],
        )
    )
    stats["package_count"] = len(packages)
    stats["singleton_package_count"] = sum(1 for package in packages if package["pair_count"] == 1)
    stats["multi_pair_package_count"] = sum(1 for package in packages if package["pair_count"] > 1)
    stats["largest_entity_count"] = max(
        (package["entity_count"] for package in packages),
        default=0,
    )
    stats["largest_pair_count"] = max(
        (package["pair_count"] for package in packages),
        default=0,
    )
    return ComponentPackageBuildResult(packages=packages, stats=stats)


def summarize_component_packages(packages: Iterable[dict[str, Any]]) -> dict[str, int | float]:
    rows = list(packages)
    package_count = len(rows)
    pair_count = sum(int(package.get("pair_count") or 0) for package in rows)
    return {
        "package_count": package_count,
        "pair_count": pair_count,
        "compression_ratio": pair_count / package_count if package_count else 0.0,
        "largest_pair_count": max(
            (int(package.get("pair_count") or 0) for package in rows),
            default=0,
        ),
        "largest_entity_count": max(
            (int(package.get("entity_count") or 0) for package in rows),
            default=0,
        ),
        "incomplete_package_count": sum(
            1 for package in rows if not bool(package.get("sample_pairs_complete"))
        ),
        "missing_summaries": sum(
            len(
                set(package.get("canonical_entity_ids") or [])
                - set((package.get("entity_summaries_by_canonical") or {}).keys())
            )
            for package in rows
        ),
    }


def _component_package(
    rows: list[tuple[EntityResolutionCandidate, uuid.UUID, uuid.UUID]],
    *,
    entity_summaries_by_id: dict[uuid.UUID, dict[str, Any]],
    max_pairs_per_component: int,
    stats: dict[str, int],
) -> dict[str, Any]:
    canonical_ids = sorted(
        {source for _, source, _ in rows} | {candidate for _, _, candidate in rows},
        key=str,
    )
    scores = [float(candidate.score or 0.0) for candidate, _, _ in rows]
    source_kinds = Counter(candidate.source_kind for candidate, _, _ in rows)
    decision_ids = sorted(
        str(candidate.decision_id) for candidate, _, _ in rows if candidate.decision_id is not None
    )
    sample_pairs = [
        _candidate_sample_pair(
            candidate,
            source_canonical_id=source_canonical_id,
            candidate_canonical_id=candidate_canonical_id,
        )
        for candidate, source_canonical_id, candidate_canonical_id in rows
    ]
    sample_pairs.sort(
        key=lambda pair: (
            -pair["score"],
            pair["pair_key"],
            pair["candidate_id"] or "",
        )
    )
    sample_limit = max(0, max_pairs_per_component)
    sample_pairs_complete = sample_limit >= len(sample_pairs)
    member_ids_by_canonical: dict[str, set[str]] = {
        str(canonical_id): set() for canonical_id in canonical_ids
    }
    for pair in sample_pairs:
        member_ids_by_canonical[pair["source_canonical_entity_id"]].add(pair["source_entity_id"])
        member_ids_by_canonical[pair["candidate_canonical_entity_id"]].add(
            pair["candidate_entity_id"]
        )

    summaries = {}
    entities = []
    for canonical_id in canonical_ids:
        summary = entity_summaries_by_id.get(canonical_id)
        if summary is None:
            stats["skipped_missing_summary"] += 1
            summary = {"canonical_entity_id": str(canonical_id), "missing": True}
        summaries[str(canonical_id)] = summary
        entities.append({"canonical_entity_id": str(canonical_id), **summary})

    return {
        "schema": "lodge.identity_resolution.review_component_package.v1",
        "package_id": f"component:{':'.join(str(canonical_id) for canonical_id in canonical_ids)}",
        "canonical_entity_ids": [str(canonical_id) for canonical_id in canonical_ids],
        "cluster_key": ":".join(str(canonical_id) for canonical_id in canonical_ids),
        "decision_count": len(decision_ids),
        "decision_count_represented": len(decision_ids),
        "decision_ids": decision_ids,
        "entities": entities,
        "entities_truncated": False,
        "entity_count": len(canonical_ids),
        "entity_summaries_by_canonical": summaries,
        "entity_type": rows[0][0].entity_type_name if rows else "",
        "entity_type_name": rows[0][0].entity_type_name if rows else "",
        "max_score": max(scores) if scores else 0.0,
        "mean_score": sum(scores) / len(scores) if scores else 0.0,
        "member_entity_ids_by_canonical": {
            canonical_id: sorted(member_ids)
            for canonical_id, member_ids in member_ids_by_canonical.items()
        },
        "pair_count": len(rows),
        "sample_pairs": sample_pairs[:sample_limit],
        "sample_pairs_complete": sample_pairs_complete,
        "source_kinds": dict(sorted(source_kinds.items())),
    }


def _candidate_sample_pair(
    candidate: EntityResolutionCandidate,
    *,
    source_canonical_id: uuid.UUID,
    candidate_canonical_id: uuid.UUID,
) -> dict[str, Any]:
    return {
        "action": candidate.action,
        "candidate_canonical_entity_id": str(candidate_canonical_id),
        "candidate_entity_id": str(candidate.candidate_entity_id),
        "candidate_id": str(candidate.id) if candidate.id is not None else None,
        "decision_id": str(candidate.decision_id) if candidate.decision_id is not None else None,
        "evidence": dict(candidate.evidence or {}),
        "explanation": candidate.explanation,
        "pair_key": candidate.pair_key,
        "score": float(candidate.score or 0.0),
        "source_canonical_entity_id": str(source_canonical_id),
        "source_entity_id": str(candidate.source_entity_id),
        "source_kind": candidate.source_kind,
    }


def _entity_summaries_by_id(
    session: Session,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, dict[str, Any]]:
    if not entity_ids:
        return {}
    bind_values = []
    params: dict[str, uuid.UUID] = {}
    for index, entity_id in enumerate(sorted(entity_ids, key=str)):
        bind_name = f"entity_id_{index}"
        bind_values.append(f":{bind_name}")
        params[bind_name] = entity_id
    rows = (
        session.execute(
            text(
                f"""
                SELECT
                    id,
                    entity_type,
                    canonical_name,
                    aliases,
                    mention_count,
                    context_summary,
                    source_asset_kind,
                    source_asset_id
                FROM entities
                WHERE id IN ({", ".join(bind_values)})
                """
            ),
            params,
        )
        .mappings()
        .all()
    )
    return {
        row["id"]: {
            "aliases": list(row["aliases"] or [])[:8],
            "canonical_name": row["canonical_name"],
            "context_summary": _truncate_text(str(row["context_summary"] or ""), 500),
            "entity_id": str(row["id"]),
            "entity_type": row["entity_type"],
            "mention_count": int(row["mention_count"] or 0),
            "source_asset_id": (
                str(row["source_asset_id"]) if row["source_asset_id"] is not None else None
            ),
            "source_asset_kind": row["source_asset_kind"],
        }
        for row in rows
    }


def _truncate_text(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 3)].rstrip() + "..."


class _UnionFind:
    def __init__(self) -> None:
        self._parents: dict[uuid.UUID, uuid.UUID] = {}

    def find(self, item: uuid.UUID) -> uuid.UUID:
        parent = self._parents.setdefault(item, item)
        if parent != item:
            parent = self.find(parent)
            self._parents[item] = parent
        return parent

    def union(self, left: uuid.UUID, right: uuid.UUID) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root == right_root:
            return
        if str(right_root) < str(left_root):
            left_root, right_root = right_root, left_root
        self._parents[right_root] = left_root


__all__ = [
    "ComponentPackageBuildResult",
    "build_review_component_packages",
    "review_component_packages_from_candidates",
    "summarize_component_packages",
]
