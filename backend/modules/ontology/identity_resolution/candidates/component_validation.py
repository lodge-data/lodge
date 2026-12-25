"""Pre-acceptance safety checks for probabilistic merge components."""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass

from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_CANNOT_LINK,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityGraphRevision,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.identity_resolution.candidates.component_graph_constraints import (
    canonical_relationship_adjacency,
    component_properties_by_canonical,
    protected_cannot_link_adjacency,
)
from backend.modules.ontology.identity_resolution.candidates.component_relationship_types import (
    canonical_ranks_for_components,
    canonical_relationship_endpoint_types,
    prospective_endpoint_type_mismatches,
)
from backend.modules.ontology.identity_resolution.candidates.property_conflicts import (
    conflicting_property_paths,
    unverified_property_paths,
)

RELATIONSHIP_COLLAPSE_BLOCK_REASON = "would_collapse_relationship"
RELATIONSHIP_ENDPOINT_TYPE_BLOCK_REASON = "would_violate_relationship_endpoint_type"
REQUIRED_PROPERTY_BLOCK_REASON = "unverified_required_property"
PROPERTY_CONFLICT_BLOCK_REASON = "would_combine_conflicting_properties"
PROTECTED_CANNOT_LINK_BLOCK_REASON = "would_violate_protected_cannot_link"
_REVIEW_BLOCK_REASONS = frozenset(
    {
        RELATIONSHIP_COLLAPSE_BLOCK_REASON,
        RELATIONSHIP_ENDPOINT_TYPE_BLOCK_REASON,
        REQUIRED_PROPERTY_BLOCK_REASON,
    }
)


@dataclass(frozen=True)
class ComponentValidationStats:
    held_for_review: int
    blocked_as_cannot_link: int
    blocked_reasons: dict[str, int]


class _UnionFind:
    def __init__(self) -> None:
        self.parents: dict[uuid.UUID, uuid.UUID] = {}
        self.members: dict[uuid.UUID, set[uuid.UUID]] = {}

    def find(self, entity_id: uuid.UUID) -> uuid.UUID:
        if entity_id not in self.parents:
            self.parents[entity_id] = entity_id
            self.members[entity_id] = {entity_id}
        parent = self.parents[entity_id]
        if parent != entity_id:
            parent = self.find(parent)
            self.parents[entity_id] = parent
        return parent

    def union(self, left: uuid.UUID, right: uuid.UUID) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root == right_root:
            return
        if len(self.members[left_root]) < len(self.members[right_root]):
            left_root, right_root = right_root, left_root
        self.parents[right_root] = left_root
        self.members[left_root].update(self.members.pop(right_root))


def hold_relationship_collapsing_auto_merges(
    session: Session,
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
    candidates: list[EntityResolutionCandidate],
) -> ComponentValidationStats:
    """Greedily retain edges that preserve component identity constraints.

    An accepted relationship between two current canonical entities is evidence
    that they are distinct graph nodes. Merging their components would turn that
    relationship into a self-loop, so the edge is held for review. Directional
    ``specialization_of`` is exempt because activation deliberately suppresses
    that relationship when later evidence establishes identity.
    """

    ordered = sorted(
        (
            candidate
            for candidate in candidates
            if candidate.action == RESOLUTION_CANDIDATE_AUTO_MERGE
            and candidate.source_entity_id is not None
            and candidate.candidate_entity_id is not None
        ),
        key=lambda candidate: (-candidate.score, candidate.pair_key),
    )
    if not ordered:
        return ComponentValidationStats(
            held_for_review=0,
            blocked_as_cannot_link=0,
            blocked_reasons={},
        )
    revision_id = active_entity_graph_revision_id(session, project_id=run.project_id)
    candidate_entity_ids = {
        entity_id
        for candidate in ordered
        for entity_id in (candidate.source_entity_id, candidate.candidate_entity_id)
        if entity_id is not None
    }
    adjacency = (
        canonical_relationship_adjacency(
            session,
            revision_id=revision_id,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            canonical_entity_ids=candidate_entity_ids,
        )
        if revision_id is not None
        else {}
    )
    protected_cannot_links = protected_cannot_link_adjacency(
        session,
        revision_id=revision_id,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        entity_type_name=run.entity_type_name,
    )
    revision = session.get(EntityGraphRevision, revision_id) if revision_id is not None else None
    ranks_by_entity_id = (
        canonical_ranks_for_components(
            session,
            revision=revision,
            entity_ids=candidate_entity_ids,
        )
        if revision is not None
        else {}
    )
    required_types_by_entity_id = (
        canonical_relationship_endpoint_types(
            session,
            revision_id=revision_id,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            canonical_entity_ids=candidate_entity_ids,
        )
        if revision_id is not None
        else {}
    )
    component_properties = component_properties_by_canonical(
        session,
        revision_id=revision_id,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        canonical_entity_ids=candidate_entity_ids,
    )
    property_rules = list(contract.cannot_link_rules or [])
    union = _UnionFind()
    blocked = Counter[str]()
    for candidate in ordered:
        left_id = candidate.source_entity_id
        right_id = candidate.candidate_entity_id
        assert left_id is not None and right_id is not None
        left_root = union.find(left_id)
        right_root = union.find(right_id)
        if left_root == right_root:
            continue
        left_members = union.members[left_root]
        right_members = union.members[right_root]
        smaller, target_root = (
            (left_members, right_root)
            if len(left_members) <= len(right_members)
            else (right_members, left_root)
        )
        collapses_relationship = any(
            union.find(neighbor) == target_root
            for member_id in smaller
            for neighbor in adjacency.get(member_id, ())
        )
        if collapses_relationship:
            _hold_candidate(
                candidate,
                RELATIONSHIP_COLLAPSE_BLOCK_REASON,
                detail="collapse an accepted relationship into a self-loop",
            )
            session.add(candidate)
            blocked[RELATIONSHIP_COLLAPSE_BLOCK_REASON] += 1
            continue
        endpoint_type_mismatch = prospective_endpoint_type_mismatches(
            component_entity_ids=left_members | right_members,
            ranks_by_entity_id=ranks_by_entity_id,
            required_types_by_entity_id=required_types_by_entity_id,
        )
        if endpoint_type_mismatch is not None:
            canonical_type, required_types = endpoint_type_mismatch
            _hold_candidate(
                candidate,
                RELATIONSHIP_ENDPOINT_TYPE_BLOCK_REASON,
                detail=(
                    f"select canonical type {canonical_type or 'unknown'} while accepted "
                    f"relationships require {', '.join(required_types)}"
                ),
            )
            session.add(candidate)
            blocked[RELATIONSHIP_ENDPOINT_TYPE_BLOCK_REASON] += 1
            continue
        violates_protected_cannot_link = any(
            union.find(neighbor) == target_root
            for member_id in smaller
            for neighbor in protected_cannot_links.get(member_id, ())
        )
        if violates_protected_cannot_link:
            _block_candidate_as_cannot_link(
                candidate,
                reason=PROTECTED_CANNOT_LINK_BLOCK_REASON,
                detail="reconnect components separated by an operator correction",
            )
            session.add(candidate)
            blocked[PROTECTED_CANNOT_LINK_BLOCK_REASON] += 1
            continue
        property_conflicts = {
            conflict
            for left_member in left_members
            for right_member in right_members
            for left_properties in component_properties.get(left_member, ({},))
            for right_properties in component_properties.get(right_member, ({},))
            for conflict in conflicting_property_paths(
                left_properties,
                right_properties,
                rules=property_rules,
            )
        }
        if property_conflicts:
            _block_candidate_as_cannot_link(
                candidate,
                reason=PROPERTY_CONFLICT_BLOCK_REASON,
                detail=", ".join(sorted(property_conflicts)),
            )
            session.add(candidate)
            blocked[PROPERTY_CONFLICT_BLOCK_REASON] += 1
            continue
        unverified = unverified_property_paths(
            (
                properties
                for member in left_members | right_members
                for properties in component_properties.get(member, ({},))
            ),
            rules=property_rules,
        )
        if unverified:
            _hold_candidate(
                candidate,
                REQUIRED_PROPERTY_BLOCK_REASON,
                detail=f"combine unverified required facts: {', '.join(unverified)}",
            )
            session.add(candidate)
            blocked[REQUIRED_PROPERTY_BLOCK_REASON] += 1
            continue
        union.union(left_root, right_root)

    return ComponentValidationStats(
        held_for_review=sum(blocked.get(reason, 0) for reason in _REVIEW_BLOCK_REASONS),
        blocked_as_cannot_link=sum(
            count for reason, count in blocked.items() if reason not in _REVIEW_BLOCK_REASONS
        ),
        blocked_reasons=dict(blocked),
    )


def apply_component_validation_stats(
    *,
    action_counts: Counter[str],
    run_stats: dict[str, object],
    validation: ComponentValidationStats,
) -> None:
    """Keep persisted action counts and operator metadata consistent."""

    held = validation.held_for_review
    cannot_link = validation.blocked_as_cannot_link
    blocked_total = held + cannot_link
    if not blocked_total:
        return
    action_counts[RESOLUTION_CANDIDATE_AUTO_MERGE] -= blocked_total
    action_counts[RESOLUTION_CANDIDATE_REVIEW] += held
    action_counts[RESOLUTION_CANDIDATE_CANNOT_LINK] += cannot_link
    probabilistic = run_stats.get("probabilistic")
    if not isinstance(probabilistic, dict):
        return
    probabilistic["auto_merge"] = max(
        int(probabilistic.get("auto_merge") or 0) - blocked_total,
        0,
    )
    probabilistic["review_total"] = int(probabilistic.get("review_total") or 0) + held
    probabilistic["cannot_link"] = int(probabilistic.get("cannot_link") or 0) + cannot_link
    reasons = dict(probabilistic.get("auto_merge_blocked_reasons") or {})
    for reason, count in validation.blocked_reasons.items():
        reasons[reason] = int(reasons.get(reason) or 0) + count
    probabilistic["auto_merge_blocked_reasons"] = dict(sorted(reasons.items()))


def _hold_candidate(
    candidate: EntityResolutionCandidate,
    reason: str,
    *,
    detail: str | None = None,
) -> None:
    evidence = dict(candidate.evidence or {})
    reasons = list(evidence.get("auto_merge_blocked_reasons") or [])
    if reason not in reasons:
        reasons.append(reason)
    evidence["auto_merge_blocked_reasons"] = reasons
    candidate.evidence = evidence
    candidate.action = RESOLUTION_CANDIDATE_REVIEW
    candidate.explanation = (
        "M3 reranker ruled the pair the same entity, but merging its components would "
        f"{detail or 'violate an accepted graph constraint'}; held for repair."
    )


def _block_candidate_as_cannot_link(
    candidate: EntityResolutionCandidate,
    *,
    reason: str,
    detail: str,
) -> None:
    evidence = dict(candidate.evidence or {})
    reasons = list(evidence.get("auto_merge_blocked_reasons") or [])
    if reason not in reasons:
        reasons.append(reason)
    evidence["auto_merge_blocked_reasons"] = reasons
    candidate.evidence = evidence
    candidate.action = RESOLUTION_CANDIDATE_CANNOT_LINK
    candidate.source_kind = "cannot_link"
    candidate.explanation = f"Merging these components would {detail}; recorded as a cannot-link."


__all__ = [
    "ComponentValidationStats",
    "PROPERTY_CONFLICT_BLOCK_REASON",
    "PROTECTED_CANNOT_LINK_BLOCK_REASON",
    "RELATIONSHIP_ENDPOINT_TYPE_BLOCK_REASON",
    "apply_component_validation_stats",
    "hold_relationship_collapsing_auto_merges",
]
