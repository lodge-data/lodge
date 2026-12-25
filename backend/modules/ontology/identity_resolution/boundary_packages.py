"""Review-boundary packages for component-level identity adjudication.

Pair scorers produce edges, but operators and LLM judges should usually
review boundaries between canonical components. This module groups review-band
candidate pairs by the canonical component pair they would connect.
"""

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
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    AllWorld,
    comparable_entity_types,
)
from backend.modules.ontology.read_models.revision import (
    active_entity_graph_revision_id_for_project,
)


def apply_comparable_type_filter(
    stmt: Any,
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> Any:
    """Narrow a candidate query to ``entity_type_name``'s comparable family.

    Review packages are no longer partitioned by exact type: a candidate scoped
    to any type in the rigid family (parish, organization, ...) loads together so
    the union-find can form one cross-type review component. The wildcard scope
    loads every type (no filter).
    """

    comparable = comparable_entity_types(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type=entity_type_name,
    )
    if isinstance(comparable, AllWorld):
        return stmt
    return stmt.where(col(EntityResolutionCandidate.entity_type_name).in_(comparable))


@dataclass(frozen=True)
class BoundaryPackageBuildResult:
    packages: list[dict[str, Any]]
    stats: dict[str, int]


def build_review_boundary_packages(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    entity_type_name: str | None = None,
    run_id: uuid.UUID | None = None,
    limit: int = 5000,
    max_pairs_per_boundary: int = 12,
) -> BoundaryPackageBuildResult:
    """Load review candidates and group them by active canonical boundary."""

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
    return review_boundary_packages_from_candidates(
        candidates,
        canonical_entity_ids_by_member=canonical_ids_by_member,
        max_pairs_per_boundary=max_pairs_per_boundary,
    )


def _canonical_ids_by_member(
    session: Session,
    *,
    active_revision_id: uuid.UUID | None,
    member_ids: set[uuid.UUID],
) -> dict[uuid.UUID, uuid.UUID]:
    canonical_ids_by_member = {entity_id: entity_id for entity_id in member_ids}
    if active_revision_id is None or not member_ids:
        return canonical_ids_by_member

    bind_values = []
    params: dict[str, uuid.UUID] = {"active_revision_id": active_revision_id}
    for index, member_id in enumerate(sorted(member_ids, key=str)):
        bind_name = f"member_id_{index}"
        bind_values.append(f"(:{bind_name})")
        params[bind_name] = member_id

    rows = (
        session.execute(
            text(
                f"""
                WITH RECURSIVE
                candidate_member_ids(entity_id) AS (
                    VALUES {", ".join(bind_values)}
                ),
                {
                    effective_revision_membership_cte(
                        include_self_overrides=True,
                        member_entity_filter_sql=(
                            "membership.member_entity_id IN "
                            "(SELECT entity_id FROM candidate_member_ids)"
                        ),
                    )
                }
                SELECT member_entity_id, canonical_entity_id
                FROM effective_revision_memberships
                """
            ),
            params,
        )
        .mappings()
        .all()
    )
    for row in rows:
        canonical_ids_by_member[row["member_entity_id"]] = row["canonical_entity_id"]
    return canonical_ids_by_member


def review_boundary_packages_from_candidates(
    candidates: Iterable[EntityResolutionCandidate],
    *,
    canonical_entity_ids_by_member: dict[uuid.UUID, uuid.UUID] | None = None,
    max_pairs_per_boundary: int = 12,
) -> BoundaryPackageBuildResult:
    """Group pair-level review candidates into canonical boundary packages."""

    canonical_entity_ids_by_member = canonical_entity_ids_by_member or {}
    stats = {
        "considered": 0,
        "packaged_pairs": 0,
        "package_count": 0,
        "skipped_missing_entity_id": 0,
        "skipped_non_review": 0,
        "skipped_same_component": 0,
    }
    # Grouped by canonical boundary only (not by type): two same-family
    # candidates typed differently but connecting the same two components form
    # one boundary package. Each endpoint's true type stays on its entity
    # summary, and the package label is the first-seen candidate's scope.
    grouped: dict[tuple[uuid.UUID, uuid.UUID], dict[str, Any]] = {}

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

        boundary_pair_key = _ordered_boundary_key(source_canonical_id, candidate_canonical_id)
        package = grouped.setdefault(
            boundary_pair_key,
            _empty_package(
                boundary_key=boundary_pair_key,
                entity_type_name=candidate.entity_type_name,
            ),
        )
        package["_scores"].append(float(candidate.score or 0.0))
        package["_source_kinds"][candidate.source_kind] += 1
        package["_member_ids_by_canonical"][str(source_canonical_id)].add(
            str(candidate.source_entity_id)
        )
        package["_member_ids_by_canonical"][str(candidate_canonical_id)].add(
            str(candidate.candidate_entity_id)
        )
        if candidate.decision_id is not None:
            package["_decision_ids"].add(str(candidate.decision_id))
        package["sample_pairs"].append(
            _candidate_sample_pair(
                candidate,
                source_canonical_id=source_canonical_id,
                candidate_canonical_id=candidate_canonical_id,
            )
        )
        stats["packaged_pairs"] += 1

    packages = [_finalize_package(package, max_pairs_per_boundary) for package in grouped.values()]
    packages.sort(
        key=lambda package: (
            -package["max_score"],
            -package["pair_count"],
            package["boundary_key"],
        )
    )
    stats["package_count"] = len(packages)
    return BoundaryPackageBuildResult(packages=packages, stats=stats)


def _empty_package(
    *,
    boundary_key: tuple[uuid.UUID, uuid.UUID],
    entity_type_name: str,
) -> dict[str, Any]:
    left_id, right_id = boundary_key
    return {
        "boundary_key": f"{left_id}:{right_id}",
        "canonical_entity_ids": [str(left_id), str(right_id)],
        "entity_type_name": entity_type_name,
        "sample_pairs": [],
        "_scores": [],
        "_source_kinds": Counter(),
        "_decision_ids": set(),
        "_member_ids_by_canonical": {str(left_id): set(), str(right_id): set()},
    }


def _finalize_package(
    package: dict[str, Any],
    max_pairs_per_boundary: int,
) -> dict[str, Any]:
    sample_limit = max(0, max_pairs_per_boundary)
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


def _ordered_boundary_key(
    left_id: uuid.UUID,
    right_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID]:
    if str(left_id) <= str(right_id):
        return left_id, right_id
    return right_id, left_id


__all__ = [
    "BoundaryPackageBuildResult",
    "build_review_boundary_packages",
    "review_boundary_packages_from_candidates",
]
