from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.stress_fixture import (
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)


def test_stress_fixture_uses_batch_scoped_ordered_relationship_ids(
    db_session: Session,
    project: Project,
) -> None:
    create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-ordered-ids",
            author_groups=3,
            author_duplicates=1,
            publication_groups=3,
            publication_duplicates=1,
            institution_groups=1,
            institution_duplicates=1,
            relationships=3,
            derived_mentions=0,
            same_name_author_groups=0,
        ),
    )

    authored_relationship_ids = db_session.execute(
        text(
            """
            SELECT replace(id::text, '-', '') AS hex_id
            FROM entity_relationships
            WHERE project_id = :project_id
              AND write_scope = 'unit-ordered-ids'
              AND relationship_type = 'stress_authored'
            ORDER BY source_locator->>'edge_index'
            """
        ),
        {"project_id": project.id},
    ).all()

    assert [row.hex_id[-16:] for row in authored_relationship_ids] == [
        "0000000000000001",
        "0000000000000002",
        "0000000000000003",
    ]
    assert len({row.hex_id[:16] for row in authored_relationship_ids}) == 1

