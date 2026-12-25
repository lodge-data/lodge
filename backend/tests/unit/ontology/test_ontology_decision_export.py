"""Decision exporter: real resolution decisions become labeled pairs."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.stress_fixture import (
    STRESS_AUTHOR,
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)
from backend.scripts.ontology.ontology_decision_export import decision_pair_rows
from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
    run_and_activate_resolution,
)


def test_accepted_decisions_export_as_merge_pairs_with_snapshots(
    db_session: Session,
    project: Project,
) -> None:
    create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-decision-export",
            author_groups=3,
            author_duplicates=2,
            publication_groups=1,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=2,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=0,
            pseudonym_author_groups=2,
        ),
    )
    run_and_activate_resolution(db_session, project, STRESS_AUTHOR)

    rows = list(decision_pair_rows(db_session, project_id=project.id))

    author_rows = [r for r in rows if r["entity_type"] == STRESS_AUTHOR]
    assert author_rows, "resolution must have produced accepted author decisions"
    for row in author_rows:
        assert row["label"] == "merge"
        assert row["left"].get("canonical_name")
        assert row["right"].get("canonical_name")
        assert row["evidence"]["source_kind"] == "hard_identifier"
        assert row["evidence"]["label"] == "orcid"
        assert row["provenance"]["decision_id"]
        assert row["provenance"]["decided_by_operator"] is False
    # Pseudonym groups produce cross-name merge pairs — the gold training
    # signal: completely different names labeled "merge".
    cross_name = [
        r
        for r in author_rows
        if r["left"]["canonical_name"].split()[0]
        != r["right"]["canonical_name"].split()[0]
    ]
    assert cross_name, "pseudonym fixture groups must yield cross-name merge pairs"
