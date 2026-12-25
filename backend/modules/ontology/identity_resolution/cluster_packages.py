"""Connected review-cluster packages for batched identity adjudication."""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
)
from backend.modules.ontology.identity_resolution.boundary_packages import (
    _canonical_ids_by_member,
    apply_comparable_type_filter,
)
from backend.modules.ontology.read_models.revision import (
    active_entity_graph_revision_id_for_project,
)


@dataclass(frozen=True)
class ReviewClusterPackageBuildResult:
    packages: list[dict[str, Any]]
    stats: dict[str, int]


def build_review_cluster_packages(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    entity_type_name: str | None = None,
    run_id: uuid.UUID | None = None,
    limit: int = 50000,
    max_pairs_per_cluster: int = 24,
) -> ReviewClusterPackageBuildResult:
    """Load review candidates and group connected review graph components."""

    stmt = (
        select(EntityResolutionCandidate)
        .where(col(EntityResolutionCandidate.tenant_id) == tenant_id)
        .where(col(EntityResolutionCandidate.project_id) == project_id)
        .where(col(EntityResolutionCandidate.action) == RESOLUTION_CANDIDATE_REVIEW)
        .order_by(col(EntityResolutionCandidate.score).desc())
        .limit(limit)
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
    result = review_cluster_packages_from_candidates(
        candidates,
        canonical_entity_ids_by_member=canonical_ids_by_member,
        max_pairs_per_cluster=max_pairs_per_cluster,
    )
    entity_ids = {
        uuid.UUID(entity_id)
        for package in result.packages
        for entity_id in package["canonical_entity_ids"]
    }
    _attach_entity_summaries(
        result.packages,
        _entity_summaries_by_id(session, entity_ids=entity_ids),
    )
    return result


def review_cluster_packages_from_candidates(
    candidates: Iterable[EntityResolutionCandidate],
    *,
    canonical_entity_ids_by_member: dict[uuid.UUID, uuid.UUID] | None = None,
    max_pairs_per_cluster: int = 24,
) -> ReviewClusterPackageBuildResult:
    """Group pair-level review candidates into connected review clusters.

    Boundary packages answer "which canonical component boundary is this edge
    about?" Cluster packages answer "which whole neighborhood should a judge
    consider together?" That is the useful batching primitive when no merges
    have been accepted yet and every boundary is still a singleton.
    """

    canonical_entity_ids_by_member = canonical_entity_ids_by_member or {}
    stats = {
        "considered": 0,
        "packaged_pairs": 0,
        "package_count": 0,
        "singleton_package_count": 0,
        "multi_pair_package_count": 0,
        "largest_entity_count": 0,
        "largest_pair_count": 0,
        "skipped_missing_entity_id": 0,
        "skipped_non_review": 0,
        "skipped_same_component": 0,
    }
    # Edges keyed by canonical id (not by type): same-family cross-type
    # candidates that share a component join one cluster. The candidate's scope
    # rides along only as the package's representative label.
    candidate_edges: list[tuple[uuid.UUID, uuid.UUID, str, dict[str, Any]]] = []
    union = _UnionFind()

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

        union.add(source_canonical_id)
        union.add(candidate_canonical_id)
        union.union(source_canonical_id, candidate_canonical_id)
        candidate_edges.append(
            (
                source_canonical_id,
                candidate_canonical_id,
                candidate.entity_type_name,
                _candidate_sample_pair(
                    candidate,
                    source_canonical_id=source_canonical_id,
                    candidate_canonical_id=candidate_canonical_id,
                ),
            )
        )
        stats["packaged_pairs"] += 1

    grouped: dict[uuid.UUID, dict[str, Any]] = {}
    for left, right, entity_type_name_label, sample_pair in candidate_edges:
        root = union.find(left)
        package = grouped.setdefault(
            root,
            _empty_cluster_package(entity_type_name=entity_type_name_label),
        )
        package["_canonical_entity_ids"].update((str(left), str(right)))
        package["_scores"].append(sample_pair["score"])
        package["_source_kinds"][sample_pair["source_kind"]] += 1
        package["_member_ids_by_canonical"].setdefault(
            sample_pair["source_canonical_entity_id"],
            set(),
        ).add(sample_pair["source_entity_id"])
        package["_member_ids_by_canonical"].setdefault(
            sample_pair["candidate_canonical_entity_id"],
            set(),
        ).add(sample_pair["candidate_entity_id"])
        if sample_pair["decision_id"] is not None:
            package["_decision_ids"].add(sample_pair["decision_id"])
        package["sample_pairs"].append(sample_pair)

    packages = [
        _finalize_cluster_package(package, max_pairs_per_cluster) for package in grouped.values()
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
    return ReviewClusterPackageBuildResult(packages=packages, stats=stats)


def _entity_summaries_by_id(
    session: Session,
    *,
    entity_ids: set[uuid.UUID],
) -> dict[str, dict[str, Any]]:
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
    summaries: dict[str, dict[str, Any]] = {}
    for row in rows:
        row_entity_id = str(row["id"])
        summaries[row_entity_id] = {
            "entity_id": row_entity_id,
            "entity_type": row["entity_type"],
            "canonical_name": row["canonical_name"],
            "aliases": list(row["aliases"] or [])[:8],
            "mention_count": int(row["mention_count"] or 0),
            "context_summary": _truncate_text(str(row["context_summary"] or ""), 500),
            "source_asset_kind": row["source_asset_kind"],
            "source_asset_id": (
                str(row["source_asset_id"]) if row["source_asset_id"] is not None else None
            ),
        }
    return summaries


def _attach_entity_summaries(
    packages: list[dict[str, Any]],
    summaries_by_id: dict[str, dict[str, Any]],
) -> None:
    for package in packages:
        package["entity_summaries_by_canonical"] = {
            entity_id: summaries_by_id.get(entity_id, {"entity_id": entity_id, "missing": True})
            for entity_id in package["canonical_entity_ids"]
        }


def _empty_cluster_package(*, entity_type_name: str) -> dict[str, Any]:
    return {
        "cluster_key": "",
        "canonical_entity_ids": [],
        "entity_type_name": entity_type_name,
        "sample_pairs": [],
        "_canonical_entity_ids": set(),
        "_scores": [],
        "_source_kinds": Counter(),
        "_decision_ids": set(),
        "_member_ids_by_canonical": {},
    }


def _finalize_cluster_package(
    package: dict[str, Any],
    max_pairs_per_cluster: int,
) -> dict[str, Any]:
    sample_limit = max(0, max_pairs_per_cluster)
    canonical_entity_ids = sorted(package.pop("_canonical_entity_ids"))
    scores = list(package.pop("_scores"))
    source_kinds = dict(sorted(package.pop("_source_kinds").items()))
    decision_ids = sorted(package.pop("_decision_ids"))
    member_ids_by_canonical = {
        canonical_id: sorted(member_ids)
        for canonical_id, member_ids in package.pop("_member_ids_by_canonical").items()
    }
    package["sample_pairs"].sort(
        key=lambda pair: (
            -pair["score"],
            pair["pair_key"],
            pair["candidate_id"] or "",
        )
    )
    package["sample_pairs"] = package["sample_pairs"][:sample_limit]
    package["canonical_entity_ids"] = canonical_entity_ids
    package["cluster_key"] = ":".join(canonical_entity_ids)
    package["entity_count"] = len(canonical_entity_ids)
    package["pair_count"] = len(scores)
    package["max_score"] = max(scores) if scores else 0.0
    package["mean_score"] = sum(scores) / len(scores) if scores else 0.0
    package["source_kinds"] = source_kinds
    package["decision_count"] = len(decision_ids)
    package["decision_ids"] = decision_ids
    package["member_entity_ids_by_canonical"] = member_ids_by_canonical
    return package


def _candidate_sample_pair(
    candidate: EntityResolutionCandidate,
    *,
    source_canonical_id: uuid.UUID,
    candidate_canonical_id: uuid.UUID,
) -> dict[str, Any]:
    return {
        "candidate_id": str(candidate.id) if candidate.id is not None else None,
        "pair_key": candidate.pair_key,
        "source_entity_id": str(candidate.source_entity_id),
        "candidate_entity_id": str(candidate.candidate_entity_id),
        "source_canonical_entity_id": str(source_canonical_id),
        "candidate_canonical_entity_id": str(candidate_canonical_id),
        "source_kind": candidate.source_kind,
        "score": float(candidate.score or 0.0),
        "action": candidate.action,
        "explanation": candidate.explanation,
        "evidence": dict(candidate.evidence or {}),
        "decision_id": str(candidate.decision_id) if candidate.decision_id is not None else None,
    }


def _truncate_text(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 3)].rstrip() + "..."


class _UnionFind:
    def __init__(self) -> None:
        self._parents: dict[uuid.UUID, uuid.UUID] = {}

    def add(self, item: uuid.UUID) -> None:
        self._parents.setdefault(item, item)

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
    "ReviewClusterPackageBuildResult",
    "build_review_cluster_packages",
    "review_cluster_packages_from_candidates",
]
