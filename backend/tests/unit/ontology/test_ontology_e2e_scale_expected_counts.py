import uuid

from backend.modules.ontology.e2e_scale.harness import _expected_active_counts
from backend.modules.ontology.stress_fixture import (
    STRESS_PUBLICATION,
    OntologyStressFixtureConfig,
)
from backend.modules.ontology.stress_fixture.probabilistic import (
    STRESS_PROBABILISTIC_ORGANIZATION,
)


def test_expected_active_counts_include_publication_conflict_groups() -> None:
    counts = _expected_active_counts(
        OntologyStressFixtureConfig(
            project_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
            batch_tag="expected-counts",
            author_groups=4,
            author_duplicates=2,
            publication_groups=3,
            publication_duplicates=2,
            institution_groups=2,
            institution_duplicates=2,
            publication_conflict_groups=1,
        )
    )

    assert counts[STRESS_PUBLICATION] == 4


def test_expected_active_counts_include_semantic_publication_conflict_overlap() -> None:
    counts = _expected_active_counts(
        OntologyStressFixtureConfig(
            project_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
            batch_tag="semantic-expected-counts",
            publication_groups=50_000,
            publication_conflict_groups=50,
            semantic_fact_lift_rows=50_000,
        )
    )

    assert counts[STRESS_PUBLICATION] == 50_100


def test_expected_active_counts_include_probabilistic_review_groups() -> None:
    counts = _expected_active_counts(
        OntologyStressFixtureConfig(
            project_id=uuid.UUID("00000000-0000-0000-0000-000000000003"),
            batch_tag="probabilistic-expected-counts",
            probabilistic_groups=10,
            probabilistic_duplicates=3,
            probabilistic_review_groups=2,
        )
    )

    assert counts[STRESS_PROBABILISTIC_ORGANIZATION] == 14


def test_expected_active_counts_keep_probabilistic_pseudonym_groups_split() -> None:
    counts = _expected_active_counts(
        OntologyStressFixtureConfig(
            project_id=uuid.UUID("00000000-0000-0000-0000-000000000004"),
            batch_tag="pseudonym-expected-counts",
            probabilistic_groups=10,
            probabilistic_duplicates=3,
            probabilistic_review_groups=2,
            probabilistic_pseudonym_groups=3,
        )
    )

    # 5 auto groups merge to 1 each; 2 review + 3 pseudonym groups stay
    # split at 3 variants each.
    assert counts[STRESS_PROBABILISTIC_ORGANIZATION] == 5 + (2 + 3) * 3


def test_expected_active_counts_merge_asset_boundary_person_groups() -> None:
    counts = _expected_active_counts(
        OntologyStressFixtureConfig(
            project_id=uuid.UUID("00000000-0000-0000-0000-000000000006"),
            batch_tag="asset-boundary-expected-counts",
            asset_boundary_person_groups=7,
            asset_boundary_person_duplicates=3,
            asset_boundary_pseudonym_groups=2,
        )
    )

    # Every duplicate group shares a hard identifier, so the real-path lane
    # resolves to one canonical person per group.
    assert counts["stress_asset_person"] == 7


def test_expected_active_counts_keep_pseudonym_author_groups_merged() -> None:
    counts = _expected_active_counts(
        OntologyStressFixtureConfig(
            project_id=uuid.UUID("00000000-0000-0000-0000-000000000005"),
            batch_tag="pseudonym-author-expected-counts",
            author_groups=10,
            author_duplicates=2,
            same_name_author_groups=2,
            pseudonym_author_groups=3,
        )
    )

    # Pseudonym groups share a hard identifier, so they still merge to one
    # canonical author per group.
    assert counts["stress_author"] == 10
