"""Main owns a merged member branch's bundles under their ``branch_scope_id``.

A layered merge leaves a branch's bundles with ``branch_scope_id = <branch>``
and makes them Main's through ``project_main_members``
(docs/architecture/project-branch-layered-main.md). Readers and writers that scoped Main as
``branch_scope_id = <zero uuid>`` lost those bundles: Main entity pages counted
bundle-derived relationships but listed none, and a Main re-ingest left the
member's obsolete chunks beside the republished ones.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.models.projects.projects import Project
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_window_for_entity,
)
from backend.modules.ontology.read_models.relationship_hydration import relationships_by_id
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_publisher import (
    finalize_relationship_bundle_observations,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_staging import (
    stage_relationship_bundle_observations,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
    persist_relationship_bundle_values,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.tests.integration.network.network_bundled_fixtures import _seed
from backend.tests.integration.ontology.test_relationship_bundle_publisher import _run
from backend.tests.support.main_membership import create_branch, join_main
from backend.tests.support.owner_privileges import schema_owner

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _bundles(session: Session, mapping_id: uuid.UUID) -> list[tuple[uuid.UUID, int, int]]:
    """``(branch_scope_id, chunk_ordinal, observations)`` per stored chunk."""

    return [
        (row.branch_scope_id, row.chunk_ordinal, row.observations)
        for row in session.execute(
            text(
                "SELECT branch_scope_id, chunk_ordinal, "
                "cardinality(relationship_ids) AS observations "
                "FROM tabular_relationship_bundles WHERE mapping_id = :mapping_id "
                "ORDER BY chunk_ordinal, branch_scope_id"
            ),
            {"mapping_id": mapping_id},
        )
    ]


def test_main_reads_a_member_branchs_bundled_relationships(
    db_session: Session, project: Project
) -> None:
    merged = create_branch(db_session, project, "merged")
    source, target, other, overlap, physical, bundled_id = _seed(db_session, project, merged.id)
    join_main(db_session, project, merged)
    db_session.commit()
    params = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "current_project_branch_id": None,
        "relationship_ids": [overlap.id, physical.id, bundled_id],
    }

    with selected_branch_scope(None):
        full = {
            row["id"]: dict(row)
            for row in db_session.execute(text(network_relationships_sql()), params).mappings()
        }
        bounded = {
            row["id"]: dict(row)
            for row in db_session.execute(
                text(network_relationships_sql(bounded_ids=True)), params
            ).mappings()
        }
        assert set(full) == {overlap.id, physical.id, bundled_id}
        assert bounded == full
        assert bounded[bundled_id]["source_observation_count"] == 2

        rows = relationships_by_id(
            db_session, [bundled_id], project_id=project.id, tenant_id=project.tenant_id
        )
        assert set(rows) == {bundled_id}
        assert rows[bundled_id].to_entity_id == other.id

        window = relationship_read_model_window_for_entity(db_session, source.id)
        assert window.meta()["total"] == 2
        assert {row["id"] for row in window.rows} == {str(overlap.id), str(bundled_id)}, (
            "the count and the rows agree"
        )


def _observations(bundle: dict, count: int, *, offset: int = 0) -> dict:
    for index in range(offset, offset + count):
        append_relationship_bundle_observation(
            bundle,
            relationship_id=uuid.uuid5(uuid.NAMESPACE_URL, f"relationship-{index}"),
            target_entity_id=uuid.uuid5(uuid.NAMESPACE_URL, f"target-{index}"),
            evidence_id=uuid.uuid5(uuid.NAMESPACE_URL, f"evidence-{index}"),
            mapping_ordinal=0,
            valid_from=datetime(2026, 1, 1, tzinfo=UTC),
            valid_to=None,
        )
    return bundle


def _publish(
    session: Session,
    project: Project,
    run,
    owner: uuid.UUID | None,
    count: int,
    source_entity_id: uuid.UUID,
) -> None:
    scratch = RunScratch(session, run_id=run.id)
    bundle = new_relationship_bundle_value(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=owner,
        mapping_id=run.mapping_id,
        projection_run_id=uuid.uuid4(),
        relationship_projection_run_id=uuid.uuid4(),
        source_entity_id=source_entity_id,
        row_key="row",
    )
    stage_relationship_bundle_observations(
        session, [_observations(bundle, count)], run_id=run.id, generation=scratch.generation
    )
    finalize_relationship_bundle_observations(
        session,
        run_id=run.id,
        generation=scratch.generation,
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=owner,
        mapping_id=run.mapping_id,
    )


def test_main_reingest_replaces_member_bundles_without_twins(
    db_session: Session, project: Project
) -> None:
    with schema_owner(db_session):
        install_adoption_triggers(db_session)
    run = _run(db_session, project)
    merged = create_branch(db_session, project, "merged")
    source_entity_id = uuid.uuid4()
    _publish(db_session, project, run, merged.id, 5_001, source_entity_id)
    assert _bundles(db_session, run.mapping_id) == [(merged.id, 0, 5_000), (merged.id, 1, 1)]
    join_main(db_session, project, merged)

    _publish(db_session, project, run, None, 3, source_entity_id)

    # The republished chunk updates the member row in place (adoption), and the
    # member's obsolete chunk goes: no stale chunk, no Main twin.
    assert _bundles(db_session, run.mapping_id) == [(merged.id, 0, 3)]


def test_main_direct_write_folds_into_member_bundles(db_session: Session, project: Project) -> None:
    with schema_owner(db_session):
        install_adoption_triggers(db_session)
    run = _run(db_session, project)
    merged = create_branch(db_session, project, "merged")
    shared = {
        "tenant_id": project.tenant_id,
        "project_id": project.id,
        "mapping_id": run.mapping_id,
        "projection_run_id": uuid.uuid4(),
        "relationship_projection_run_id": uuid.uuid4(),
        "source_entity_id": uuid.uuid4(),
        "row_key": "row",
    }
    member = new_relationship_bundle_value(project_branch_id=merged.id, **shared)
    persist_relationship_bundle_values(db_session, [_observations(member, 5_001)])
    assert _bundles(db_session, run.mapping_id) == [(merged.id, 0, 5_000), (merged.id, 1, 1)]
    join_main(db_session, project, merged)

    # Same run, new fragment: Main merges it with the member's observations.
    main = new_relationship_bundle_value(project_branch_id=None, **shared)
    persist_relationship_bundle_values(db_session, [_observations(main, 2, offset=5_001)])

    assert _bundles(db_session, run.mapping_id) == [(merged.id, 0, 5_000), (merged.id, 1, 3)]
