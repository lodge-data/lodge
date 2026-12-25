from __future__ import annotations

import uuid

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_AUTO_MERGE,
    RESOLUTION_CANDIDATE_REVIEW,
    EntityResolutionCandidate,
)
from backend.modules.ontology.identity_resolution.component_packages import (
    review_component_packages_from_candidates,
    summarize_component_packages,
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
    source_kind: str = "learned_sample",
    decision_id: uuid.UUID | None = None,
) -> EntityResolutionCandidate:
    return EntityResolutionCandidate(
        id=_uuid(1000 + index),
        tenant_id=_uuid(1),
        project_id=_uuid(2),
        run_id=_uuid(3),
        contract_id=_uuid(4),
        contract_version=1,
        entity_type_name="location",
        pair_key=f"pair-{index}",
        source_entity_id=source_entity_id,
        candidate_entity_id=candidate_entity_id,
        source_kind=source_kind,
        score=score,
        action=action,
        explanation=f"candidate {index}",
        evidence={"learned_score": score},
        decision_id=decision_id,
    )


def _summary(entity_id: uuid.UUID, name: str) -> dict[str, object]:
    return {
        "aliases": [name],
        "canonical_name": name,
        "context_summary": "",
        "entity_id": str(entity_id),
        "entity_type": "location",
        "mention_count": 1,
        "source_asset_id": None,
        "source_asset_kind": "document",
    }


def test_component_packages_compress_transitive_review_edges() -> None:
    canonical_a = _uuid(10)
    canonical_b = _uuid(20)
    canonical_c = _uuid(30)
    canonical_d = _uuid(40)
    decision_id = _uuid(50)

    result = review_component_packages_from_candidates(
        [
            _candidate(
                1,
                source_entity_id=canonical_a,
                candidate_entity_id=canonical_b,
                score=0.91,
                decision_id=decision_id,
            ),
            _candidate(
                2,
                source_entity_id=canonical_b,
                candidate_entity_id=canonical_c,
                score=0.99,
            ),
            _candidate(
                3,
                source_entity_id=canonical_a,
                candidate_entity_id=canonical_c,
                score=0.84,
                source_kind="m2_knn",
            ),
            _candidate(
                4,
                source_entity_id=canonical_d,
                candidate_entity_id=canonical_c,
                score=0.77,
            ),
        ],
        entity_summaries_by_id={
            canonical_a: _summary(canonical_a, "A"),
            canonical_b: _summary(canonical_b, "B"),
            canonical_c: _summary(canonical_c, "C"),
            canonical_d: _summary(canonical_d, "D"),
        },
        max_pairs_per_component=4,
    )

    package = result.packages[0]
    assert result.stats["package_count"] == 1
    assert package["entity_count"] == 4
    assert package["pair_count"] == 4
    assert package["decision_count_represented"] == 1
    assert package["sample_pairs_complete"] is True
    assert package["package_id"].startswith("component:")
    assert {entity["canonical_name"] for entity in package["entities"]} == {"A", "B", "C", "D"}
    assert summarize_component_packages(result.packages)["compression_ratio"] == 4.0


def test_component_packages_mark_truncated_samples_incomplete() -> None:
    canonical_a = _uuid(10)
    canonical_b = _uuid(20)
    canonical_c = _uuid(30)

    result = review_component_packages_from_candidates(
        [
            _candidate(
                1,
                source_entity_id=canonical_a,
                candidate_entity_id=canonical_b,
                score=0.91,
            ),
            _candidate(
                2,
                source_entity_id=canonical_b,
                candidate_entity_id=canonical_c,
                score=0.99,
            ),
        ],
        max_pairs_per_component=1,
    )

    package = result.packages[0]
    assert package["pair_count"] == 2
    assert len(package["sample_pairs"]) == 1
    assert package["sample_pairs_complete"] is False
    assert summarize_component_packages(result.packages)["incomplete_package_count"] == 1


def test_component_packages_skip_invalid_edges_and_report_missing_summaries() -> None:
    canonical_a = _uuid(10)
    member_a = _uuid(11)
    canonical_b = _uuid(20)

    result = review_component_packages_from_candidates(
        [
            _candidate(1, source_entity_id=canonical_a, candidate_entity_id=member_a, score=0.99),
            _candidate(
                2,
                source_entity_id=canonical_a,
                candidate_entity_id=canonical_b,
                score=0.87,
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
        entity_summaries_by_id={canonical_a: _summary(canonical_a, "A")},
    )

    assert result.stats["skipped_missing_entity_id"] == 1
    assert result.stats["skipped_non_review"] == 1
    assert result.stats["skipped_same_component"] == 1
    assert result.stats["skipped_missing_summary"] == 1
    assert summarize_component_packages(result.packages)["missing_summaries"] == 0
