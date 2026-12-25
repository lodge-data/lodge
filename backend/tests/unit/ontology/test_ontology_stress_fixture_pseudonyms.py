"""Pseudonym fixture shapes and cross-name resolution fidelity coverage."""

from __future__ import annotations

import uuid
from collections import defaultdict

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_scale.resolution_fidelity import (
    resolution_fidelity_validation,
)
from backend.modules.ontology.identity_resolution.revisions.revisions import (
    active_entity_graph_revision_id,
)
from backend.modules.ontology.stress_fixture import (
    STRESS_AUTHOR,
    STRESS_INSTITUTION,
    STRESS_PUBLICATION,
    OntologyStressFixtureConfig,
    create_ontology_stress_fixture,
)
from backend.modules.ontology.stress_fixture.config import validate_stress_fixture_config
from backend.modules.ontology.stress_fixture.probabilistic import (
    STRESS_PROBABILISTIC_ORGANIZATION,
)
from backend.tests.unit.ontology.ontology_resolution_test_helpers import (
    run_and_activate_resolution,
)

_PROJECT_ID = uuid.UUID("00000000-0000-0000-0000-00000000aaaa")


def _marked_group_names(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    marker: str,
) -> dict[int, list[dict[str, str]]]:
    rows = session.execute(
        text(
            """
            SELECT
                (properties->>'group_index')::int AS group_index,
                canonical_name,
                properties
            FROM entities
            WHERE project_id = :project_id
              AND ((:tenant_id IS NULL AND tenant_id IS NULL) OR tenant_id = :tenant_id)
              AND entity_type = :entity_type
              AND (properties->>:marker)::boolean IS TRUE
            ORDER BY group_index, canonical_name
            """
        ),
        {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "entity_type": entity_type,
            "marker": marker,
        },
    ).all()
    groups: dict[int, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        groups[int(row.group_index)].append(
            {"name": row.canonical_name, "properties": dict(row.properties)}
        )
    return groups


def _assert_disjoint_names(members: list[dict[str, str]]) -> None:
    token_sets = [set(member["name"].lower().split()) for member in members]
    for index, left in enumerate(token_sets):
        for right in token_sets[index + 1 :]:
            assert not (left & right), (
                "pseudonym variants must not share any name token: "
                f"{[member['name'] for member in members]}"
            )


def test_pseudonym_author_groups_have_disjoint_names_and_shared_orcid(
    db_session: Session,
    project: Project,
) -> None:
    create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-pseudonym-shape",
            author_groups=8,
            author_duplicates=3,
            publication_groups=1,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=2,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=2,
            pseudonym_author_groups=3,
        ),
    )

    groups = _marked_group_names(
        db_session,
        project,
        entity_type=STRESS_AUTHOR,
        marker="pseudonym_group",
    )

    assert sorted(groups) == [3, 4, 5]
    for members in groups.values():
        assert len(members) == 3
        assert len({member["name"] for member in members}) == 3
        _assert_disjoint_names(members)
        assert len({member["properties"]["orcid"] for member in members}) == 1


def test_probabilistic_pseudonym_groups_have_disjoint_names_and_shared_weak_id(
    db_session: Session,
    project: Project,
) -> None:
    create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-prob-pseudonym-shape",
            author_groups=1,
            author_duplicates=2,
            publication_groups=1,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=2,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=0,
            probabilistic_groups=4,
            probabilistic_duplicates=2,
            probabilistic_review_groups=1,
            probabilistic_pseudonym_groups=2,
        ),
    )

    groups = _marked_group_names(
        db_session,
        project,
        entity_type=STRESS_PROBABILISTIC_ORGANIZATION,
        marker="probabilistic_pseudonym_group",
    )

    assert sorted(groups) == [2, 3]
    for members in groups.values():
        assert len(members) == 2
        assert len({member["name"] for member in members}) == 2
        _assert_disjoint_names(members)
        assert len({member["properties"]["wikidata_qid"] for member in members}) == 1


def test_pseudonym_resolution_merges_hard_id_groups_and_keeps_weak_id_groups_split(
    db_session: Session,
    project: Project,
    install_fake_adjudicator,
) -> None:
    # The probabilistic organization lane needs an adjudicator. The default
    # name-equality decider reproduces the intended split: pseudonym groups carry
    # disjoint names (-> distinct, stay split) while the auto group's duplicates
    # share an identical name (-> same_entity, merge). The author/publication/
    # institution lanes are deterministic_only (shared hard id), no adjudicator.
    install_fake_adjudicator()
    fixture = create_ontology_stress_fixture(
        db_session,
        config=OntologyStressFixtureConfig(
            project_id=project.id,
            batch_tag="unit-pseudonym-resolution",
            author_groups=6,
            author_duplicates=2,
            publication_groups=1,
            publication_duplicates=2,
            institution_groups=1,
            institution_duplicates=2,
            relationships=0,
            derived_mentions=0,
            same_name_author_groups=0,
            pseudonym_author_groups=3,
            probabilistic_groups=3,
            probabilistic_duplicates=2,
            probabilistic_review_groups=0,
            probabilistic_pseudonym_groups=2,
        ),
    )
    for entity_type in (
        STRESS_AUTHOR,
        STRESS_PUBLICATION,
        STRESS_INSTITUTION,
        STRESS_PROBABILISTIC_ORGANIZATION,
    ):
        run_and_activate_resolution(db_session, project, entity_type)

    validation = resolution_fidelity_validation(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        active_revision_id=active_entity_graph_revision_id(
            db_session, project_id=project.id
        ),
        fixture=fixture,
    )

    assert validation["pseudonym_author_groups"] == 3
    assert validation["unmerged_pseudonym_author_groups"] == 0
    assert validation["degenerate_name_pseudonym_author_groups"] == 0
    assert validation["probabilistic_pseudonym_groups"] == 2
    assert validation["merged_probabilistic_pseudonym_groups"] == 0
    assert validation["split_probabilistic_auto_groups"] == 0
    assert validation["split_hard_identifier_groups"] == 0


def test_stress_fixture_config_rejects_oversubscribed_pseudonym_author_groups() -> None:
    config = OntologyStressFixtureConfig(
        project_id=_PROJECT_ID,
        batch_tag="unit-pseudonym-validation",
        author_groups=4,
        same_name_author_groups=3,
        pseudonym_author_groups=2,
    )

    with pytest.raises(ValueError, match="cannot exceed author_groups"):
        validate_stress_fixture_config(config)


def test_stress_fixture_config_rejects_pseudonym_groups_with_too_many_duplicates() -> None:
    config = OntologyStressFixtureConfig(
        project_id=_PROJECT_ID,
        batch_tag="unit-pseudonym-duplicates",
        author_groups=10,
        author_duplicates=6,
        same_name_author_groups=0,
        pseudonym_author_groups=1,
    )

    with pytest.raises(ValueError, match="author_duplicates of at most 5"):
        validate_stress_fixture_config(config)


def test_stress_fixture_config_rejects_oversubscribed_probabilistic_pseudonyms() -> None:
    config = OntologyStressFixtureConfig(
        project_id=_PROJECT_ID,
        batch_tag="unit-prob-pseudonym-validation",
        probabilistic_groups=3,
        probabilistic_review_groups=2,
        probabilistic_pseudonym_groups=2,
    )

    with pytest.raises(ValueError, match="cannot exceed probabilistic_groups"):
        validate_stress_fixture_config(config)
