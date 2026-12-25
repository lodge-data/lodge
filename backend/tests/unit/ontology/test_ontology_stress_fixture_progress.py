import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.stress_fixture import (
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests", "acting_admin")


def test_semantic_fact_lift_fixture_reports_substage_progress(
    db_session: Session,
    project: Project,
) -> None:
    progress_events: list[dict] = []

    create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-semantic-progress",
            author_groups=4,
            author_duplicates=2,
            publication_groups=4,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=1,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=0,
            publication_conflict_groups=0,
            semantic_fact_lift_rows=4,
        ),
        progress_callback=progress_events.append,
    )

    assert (
        _progress_event(
            progress_events,
            stage="semantic_fact_lift",
            status="started",
        )["fact_rows"]
        == 4
    )
    assert _progress_event(
        progress_events,
        stage="semantic_fact_lift",
        status="completed",
    )["relationship_contributions"] == {
        "tabular_relationship_join": 8,
        "semantic_fact_lift": 4,
    }
    assert {
        "create_author_table",
        "create_publication_table",
        "create_fact_table",
        "create_mappings",
        "materialize_author_mapping",
        "materialize_publication_mapping",
        "materialize_fact_mapping",
        "relationship_contribution_counts",
    } <= {
        event["semantic_stage"]
        for event in progress_events
        if event.get("stage") == "semantic_fact_lift_stage" and event.get("status") == "completed"
    }
    fact_event = _progress_event(
        progress_events,
        stage="semantic_fact_lift_stage",
        status="completed",
        semantic_stage="materialize_fact_mapping",
    )
    assert {
        "row_count": 4,
        "entity_count": 4,
        "relationship_count": 12,
        "failed_row_count": 0,
    }.items() <= fact_event.items()


def _progress_event(events: list[dict], **expected: object) -> dict:
    for event in events:
        if all(event.get(key) == value for key, value in expected.items()):
            return event
    raise AssertionError(f"missing progress event: {expected!r}")
