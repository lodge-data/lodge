from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.stress_fixture import (
    STRESS_AUTHOR,
    STRESS_INSTITUTION,
    STRESS_PUBLICATION,
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)


def test_stress_fixture_activation_gates_follow_configured_duplicate_counts(
    db_session: Session,
    project: Project,
) -> None:
    payload = create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-duplicate-gates",
            author_groups=1,
            author_duplicates=3,
            publication_groups=1,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=1,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=0,
            publication_conflict_groups=0,
        ),
    )

    assert (
        payload["contracts"][STRESS_AUTHOR]["activation_gate_config"][
            "max_duplicate_block_size"
        ]
        == 3
    )
    assert (
        payload["contracts"][STRESS_PUBLICATION]["activation_gate_config"][
            "max_duplicate_block_size"
        ]
        == 2
    )
    assert (
        payload["contracts"][STRESS_INSTITUTION]["activation_gate_config"][
            "max_duplicate_block_size"
        ]
        == 1
    )
