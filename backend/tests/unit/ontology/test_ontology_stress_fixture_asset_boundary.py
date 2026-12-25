"""Asset-boundary lane: real tabular projection, resolution recall, validation."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_scale.asset_boundary import (
    asset_boundary_scope_failures,
    asset_boundary_scope_validation,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    active_entity_graph_revision_id,
)
from backend.modules.ontology.stress_fixture import (
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)
from backend.modules.ontology.stress_fixture.asset_boundary import (
    STRESS_ASSET_PERSON,
    person_record_name,
    person_rows_dataframe,
)
from backend.modules.ontology.stress_fixture.config import validate_stress_fixture_config
from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
    run_and_activate_resolution,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests", "acting_admin")

_PROJECT_ID = uuid.UUID("00000000-0000-0000-0000-00000000bbbb")


def _lane_fixture_config(project: Project, *, batch_tag: str) -> OntologyStressFixtureConfig:
    return OntologyStressFixtureConfig(
        project_id=project.id,
        batch_tag=batch_tag,
        author_groups=1,
        author_duplicates=2,
        publication_groups=1,
        publication_duplicates=2,
        institution_groups=1,
        institution_duplicates=2,
        relationships=0,
        derived_mentions=0,
        same_name_author_groups=0,
        asset_boundary_person_groups=4,
        asset_boundary_person_duplicates=2,
        asset_boundary_pseudonym_groups=2,
    )


def test_person_rows_dataframe_shapes_disjoint_pseudonym_names() -> None:
    frame = person_rows_dataframe(person_groups=4, person_duplicates=3, pseudonym_groups=2)

    assert len(frame) == 12
    assert frame["record_id"].nunique() == 12
    assert frame["display_name"].nunique() == 12
    for group in (1, 2):
        names = frame[frame["person_group"] == group]["display_name"].tolist()
        token_sets = [set(name.lower().split()) for name in names]
        for index, left in enumerate(token_sets):
            for right in token_sets[index + 1 :]:
                assert not (left & right), names
        assert set(frame[frame["person_group"] == group]["pseudonym_group"]) == {"true"}
    for group in (3, 4):
        assert set(frame[frame["person_group"] == group]["pseudonym_group"]) == {"false"}
    assert frame.groupby("person_group")["orcid"].nunique().eq(1).all()


def test_person_record_name_is_deterministic() -> None:
    assert person_record_name(group=7, variant=1, pseudonym=False) == "Asset Person 00000007"
    assert person_record_name(group=7, variant=2, pseudonym=False) == (
        "A. Person 00000007 variant 2"
    )
    assert person_record_name(group=7, variant=1, pseudonym=True) == (
        person_record_name(group=7, variant=1, pseudonym=True)
    )


def test_asset_boundary_lane_projects_through_real_tabular_path(
    db_session: Session,
    project: Project,
) -> None:
    fixture = create_ontology_stress_fixture(
        db_session,
        config=_lane_fixture_config(project, batch_tag="unit-asset-boundary"),
    )

    lane = fixture["asset_boundary"]
    assert lane["enabled"] is True
    assert lane["materialization_run"]["status"] == "completed"
    assert lane["materialization_run"]["row_count"] == 8
    assert lane["materialization_run"]["entity_count"] == 8
    row = db_session.execute(
        text(
            """
            SELECT
                count(*)::bigint AS entity_count,
                count(*) FILTER (
                    WHERE source_asset_kind = 'datatable'
                )::bigint AS datatable_entities
            FROM entities
            WHERE project_id = :project_id
              AND entity_type = :entity_type
              AND archived_at IS NULL
            """
        ),
        {"project_id": project.id, "entity_type": STRESS_ASSET_PERSON},
    ).one()
    assert int(row.entity_count) == 8
    assert int(row.datatable_entities) == 8


def test_asset_boundary_resolution_merges_groups_and_validation_passes(
    db_session: Session,
    project: Project,
) -> None:
    fixture = create_ontology_stress_fixture(
        db_session,
        config=_lane_fixture_config(project, batch_tag="unit-asset-boundary-resolve"),
    )
    run_and_activate_resolution(db_session, project, STRESS_ASSET_PERSON)

    validation = asset_boundary_scope_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        active_revision_id=active_entity_graph_revision_id(db_session, project_id=project.id),
        fixture=fixture,
    )

    assert validation["enabled"] is True
    assert validation["entity_count"] == 8
    assert validation["non_datatable_entities"] == 0
    assert validation["person_groups"] == 4
    assert validation["pseudonym_groups"] == 2
    assert validation["unmerged_groups"] == 0
    assert validation["unmerged_pseudonym_groups"] == 0
    assert validation["degenerate_name_pseudonym_groups"] == 0
    assert validation["identifier_claims"] == 8
    assert asset_boundary_scope_failures(validation) == []


def test_asset_boundary_scope_failures_report_unmerged_groups() -> None:
    failures = asset_boundary_scope_failures(
        {
            "enabled": True,
            "expected_entities": 8,
            "entity_count": 8,
            "non_datatable_entities": 1,
            "expected_person_groups": 4,
            "person_groups": 4,
            "expected_pseudonym_groups": 2,
            "pseudonym_groups": 2,
            "unmerged_groups": 3,
            "degenerate_name_pseudonym_groups": 0,
            "identifier_claims": 7,
        }
    )

    assert failures == [
        "asset-boundary lane has 1 entity(ies) whose source_asset_kind is not "
        "'datatable'; the lane must use the real asset projection path",
        "asset-boundary lane has 3 unmerged person group(s); hard-identifier "
        "resolution must merge every duplicate group projected through the "
        "real asset path",
        "asset-boundary lane has 7 source-defined identifier claim(s); "
        "expected 8 (one per projected row)",
    ]


def test_asset_boundary_config_rejects_oversubscribed_pseudonym_groups() -> None:
    config = OntologyStressFixtureConfig(
        project_id=_PROJECT_ID,
        batch_tag="unit-asset-boundary-validation",
        asset_boundary_person_groups=2,
        asset_boundary_pseudonym_groups=3,
    )

    with pytest.raises(ValueError, match="cannot exceed asset_boundary_person_groups"):
        validate_stress_fixture_config(config)


def test_asset_boundary_config_rejects_pseudonyms_with_too_many_duplicates() -> None:
    config = OntologyStressFixtureConfig(
        project_id=_PROJECT_ID,
        batch_tag="unit-asset-boundary-duplicates",
        asset_boundary_person_groups=4,
        asset_boundary_person_duplicates=6,
        asset_boundary_pseudonym_groups=1,
    )

    with pytest.raises(ValueError, match="asset_boundary_person_duplicates of at most 5"):
        validate_stress_fixture_config(config)
