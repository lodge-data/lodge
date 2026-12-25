from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityGraphRevision,
    EntityGraphRevisionMembership,
    EntityResolutionCandidate,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.boundary_packages import (
    review_boundary_packages_from_candidates,
)
from backend.modules.ontology.identity_resolution.cluster_packages import (
    review_cluster_packages_from_candidates,
)
from backend.modules.ontology.identity_resolution.runs.run_completion import (
    review_boundary_package_summary,
)


def _uuid(index: int) -> uuid.UUID:
    return uuid.UUID(f"00000000-0000-0000-0000-{index:012d}")


def _candidate(
    index: int,
    *,
    source_entity_id: uuid.UUID | None,
    candidate_entity_id: uuid.UUID | None,
    score: float,
    action: str = RESOLUTION_CANDIDATE_REVIEW,
    source_kind: str = "m2_knn",
    evidence: dict | None = None,
    decision_id: uuid.UUID | None = None,
) -> EntityResolutionCandidate:
    return EntityResolutionCandidate(
        id=_uuid(1000 + index),
        tenant_id=_uuid(1),
        project_id=_uuid(2),
        run_id=_uuid(3),
        contract_id=_uuid(4),
        contract_version=1,
        entity_type_name="organization",
        pair_key=f"pair-{index}",
        source_entity_id=source_entity_id,
        candidate_entity_id=candidate_entity_id,
        source_kind=source_kind,
        score=score,
        action=action,
        explanation=f"candidate {index}",
        evidence=evidence or {},
        decision_id=decision_id,
    )


def test_review_boundary_packages_group_candidate_pairs_by_canonical_boundary() -> None:
    canonical_a = _uuid(10)
    canonical_b = _uuid(20)
    member_a = _uuid(11)
    member_b = _uuid(21)
    outside_c = _uuid(30)
    outside_d = _uuid(40)
    decision_id = _uuid(50)

    candidates = [
        _candidate(
            1,
            source_entity_id=canonical_a,
            candidate_entity_id=canonical_b,
            score=0.71,
            evidence={"m2_distance": 0.29},
        ),
        _candidate(
            2,
            source_entity_id=member_a,
            candidate_entity_id=canonical_b,
            score=0.94,
            source_kind="m3_review_band",
            decision_id=decision_id,
        ),
        _candidate(
            3,
            source_entity_id=member_b,
            candidate_entity_id=canonical_a,
            score=0.84,
        ),
        _candidate(
            4,
            source_entity_id=outside_c,
            candidate_entity_id=outside_d,
            score=0.88,
        ),
    ]

    result = review_boundary_packages_from_candidates(
        candidates,
        canonical_entity_ids_by_member={
            member_a: canonical_a,
            member_b: canonical_b,
        },
        max_pairs_per_boundary=2,
    )

    assert result.stats == {
        "considered": 4,
        "packaged_pairs": 4,
        "package_count": 2,
        "skipped_missing_entity_id": 0,
        "skipped_non_review": 0,
        "skipped_same_component": 0,
    }
    assert [package["pair_count"] for package in result.packages] == [3, 1]

    package = result.packages[0]
    assert package["canonical_entity_ids"] == [str(canonical_a), str(canonical_b)]
    assert package["max_score"] == 0.94
    assert package["mean_score"] == (0.71 + 0.94 + 0.84) / 3
    assert package["source_kinds"] == {"m2_knn": 2, "m3_review_band": 1}
    assert package["decision_count"] == 1
    assert package["decision_ids"] == [str(decision_id)]
    assert package["member_entity_ids_by_canonical"] == {
        str(canonical_a): [str(canonical_a), str(member_a)],
        str(canonical_b): [str(canonical_b), str(member_b)],
    }
    assert [pair["pair_key"] for pair in package["sample_pairs"]] == ["pair-2", "pair-3"]
    assert package["sample_pairs"][0]["source_canonical_entity_id"] == str(canonical_a)
    assert package["sample_pairs"][0]["candidate_canonical_entity_id"] == str(canonical_b)


def test_review_boundary_packages_skip_invalid_and_same_component_pairs() -> None:
    canonical_a = _uuid(10)
    member_a = _uuid(11)
    canonical_b = _uuid(20)

    result = review_boundary_packages_from_candidates(
        [
            _candidate(
                1,
                source_entity_id=canonical_a,
                candidate_entity_id=member_a,
                score=0.99,
            ),
            _candidate(
                2,
                source_entity_id=canonical_a,
                candidate_entity_id=canonical_b,
                score=0.85,
                action=RESOLUTION_CANDIDATE_AUTO_MERGE,
            ),
            _candidate(3, source_entity_id=None, candidate_entity_id=canonical_b, score=0.77),
            _candidate(
                4,
                source_entity_id=canonical_a,
                candidate_entity_id=canonical_b,
                score=0.65,
            ),
        ],
        canonical_entity_ids_by_member={member_a: canonical_a},
    )

    assert result.stats == {
        "considered": 4,
        "packaged_pairs": 1,
        "package_count": 1,
        "skipped_missing_entity_id": 1,
        "skipped_non_review": 1,
        "skipped_same_component": 1,
    }
    assert result.packages[0]["canonical_entity_ids"] == [str(canonical_a), str(canonical_b)]
    assert result.packages[0]["sample_pairs"][0]["pair_key"] == "pair-4"


def test_review_cluster_packages_group_connected_review_neighborhoods() -> None:
    canonical_a = _uuid(10)
    canonical_b = _uuid(20)
    canonical_c = _uuid(30)
    canonical_d = _uuid(40)
    member_b = _uuid(21)
    decision_id = _uuid(50)

    result = review_cluster_packages_from_candidates(
        [
            _candidate(
                1,
                source_entity_id=canonical_a,
                candidate_entity_id=member_b,
                score=0.77,
            ),
            _candidate(
                2,
                source_entity_id=member_b,
                candidate_entity_id=canonical_c,
                score=0.95,
                source_kind="m3_review_band",
                decision_id=decision_id,
            ),
            _candidate(
                3,
                source_entity_id=canonical_a,
                candidate_entity_id=canonical_c,
                score=0.83,
            ),
            _candidate(
                4,
                source_entity_id=canonical_d,
                candidate_entity_id=_uuid(41),
                score=0.72,
            ),
        ],
        canonical_entity_ids_by_member={member_b: canonical_b},
        max_pairs_per_cluster=2,
    )

    assert result.stats == {
        "considered": 4,
        "packaged_pairs": 4,
        "package_count": 2,
        "singleton_package_count": 1,
        "multi_pair_package_count": 1,
        "largest_entity_count": 3,
        "largest_pair_count": 3,
        "skipped_missing_entity_id": 0,
        "skipped_non_review": 0,
        "skipped_same_component": 0,
    }
    assert [package["pair_count"] for package in result.packages] == [3, 1]

    cluster = result.packages[0]
    assert cluster["entity_count"] == 3
    assert cluster["canonical_entity_ids"] == [
        str(canonical_a),
        str(canonical_b),
        str(canonical_c),
    ]
    assert cluster["max_score"] == 0.95
    assert cluster["mean_score"] == (0.77 + 0.95 + 0.83) / 3
    assert cluster["source_kinds"] == {"m2_knn": 2, "m3_review_band": 1}
    assert cluster["decision_count"] == 1
    assert cluster["decision_ids"] == [str(decision_id)]
    assert cluster["member_entity_ids_by_canonical"] == {
        str(canonical_a): [str(canonical_a)],
        str(canonical_b): [str(member_b)],
        str(canonical_c): [str(canonical_c)],
    }
    assert [pair["pair_key"] for pair in cluster["sample_pairs"]] == ["pair-2", "pair-3"]


def test_review_cluster_packages_skip_invalid_non_review_and_same_component_pairs() -> None:
    canonical_a = _uuid(10)
    member_a = _uuid(11)
    canonical_b = _uuid(20)

    result = review_cluster_packages_from_candidates(
        [
            _candidate(
                1,
                source_entity_id=canonical_a,
                candidate_entity_id=member_a,
                score=0.99,
            ),
            _candidate(
                2,
                source_entity_id=canonical_a,
                candidate_entity_id=canonical_b,
                score=0.85,
                action=RESOLUTION_CANDIDATE_AUTO_MERGE,
            ),
            _candidate(3, source_entity_id=None, candidate_entity_id=canonical_b, score=0.77),
            _candidate(
                4,
                source_entity_id=canonical_a,
                candidate_entity_id=canonical_b,
                score=0.65,
            ),
        ],
        canonical_entity_ids_by_member={member_a: canonical_a},
    )

    assert result.stats == {
        "considered": 4,
        "packaged_pairs": 1,
        "package_count": 1,
        "singleton_package_count": 1,
        "multi_pair_package_count": 0,
        "largest_entity_count": 2,
        "largest_pair_count": 1,
        "skipped_missing_entity_id": 1,
        "skipped_non_review": 1,
        "skipped_same_component": 1,
    }
    assert result.packages[0]["canonical_entity_ids"] == [str(canonical_a), str(canonical_b)]
    assert result.packages[0]["sample_pairs"][0]["pair_key"] == "pair-4"


def test_review_boundary_package_summary_uses_revision_canonical_members(
    db_session: Session,
    project: Project,
) -> None:
    canonical_a = _uuid(10)
    member_a = _uuid(11)
    canonical_b = _uuid(20)
    db_session.add_all(
        [
            Entity(
                id=canonical_a,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="organization",
                canonical_name="Canonical A",
            ),
            Entity(
                id=member_a,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="organization",
                canonical_name="Member A",
            ),
            Entity(
                id=canonical_b,
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type="organization",
                canonical_name="Canonical B",
            ),
        ]
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="inactive",
        source_kind="test",
    )
    db_session.add(revision)
    db_session.flush()
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical_a,
            member_entity_id=member_a,
            membership_status="merged",
        )
    )
    db_session.flush()

    summary = review_boundary_package_summary(
        db_session,
        candidates=[
            _candidate(
                1,
                source_entity_id=canonical_a,
                candidate_entity_id=canonical_b,
                score=0.91,
            ),
            _candidate(
                2,
                source_entity_id=member_a,
                candidate_entity_id=canonical_b,
                score=0.92,
            ),
        ],
        revision=revision,
        sample_package_limit=1,
        sample_pairs_per_boundary=1,
    )

    assert summary["stats"]["package_count"] == 1
    assert summary["stats"]["packaged_pairs"] == 2
    assert summary["sample_packages"][0]["pair_count"] == 2
    assert summary["sample_packages"][0]["canonical_entity_ids"] == [
        str(canonical_a),
        str(canonical_b),
    ]
    assert len(summary["sample_packages"][0]["sample_pairs"]) == 1
