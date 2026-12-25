"""A hosted-app read's version moves exactly when a change it can observe commits.

A tabular projection run rewrites a project's profiles, contributions and runs
many times an hour, mostly with the same content. The read journal (migrations
0907, 0909, 0911) keeps each cached read current across the parts of such a
rewrite it cannot observe, and moves it for every part it can.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.public_apps import viewer_read_cache
from backend.core.ontology.relationship_access_sql import bundle_source_row_exists_sql
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets.types import AssetKind
from backend.tests.api.operations.test_public_app_operational_runtime import _task
from backend.tests.api.operations.test_public_app_operational_runtime import (
    operational_project as operational_project,
)
from backend.tests.support.guest_access import owner_role
from backend.tests.support.read_cache import public_app_commit_boundary

pytestmark = pytest.mark.integration

RUNTIME = "public_app_operational_runtime"
PAGE = "public_app_page_entities"
RELATIONSHIPS = "public_app_list_relationships"
READS = (RUNTIME, PAGE, RELATIONSHIPS)


def _fences_after(
    db_session: Session, project: Project, statement: str, **params
) -> dict[str, str]:
    """Each read's version once ``statement`` has committed in an earlier transaction."""

    with owner_role(db_session):
        db_session.execute(text(statement), params)
    db_session.commit()
    public_app_commit_boundary(db_session)
    fences = {read: viewer_read_cache.read_fence(db_session, project.id, read) for read in READS}
    assert all(fences.values())
    return fences  # type: ignore[return-value]


def _moved(before: dict[str, str], after: dict[str, str]) -> set[str]:
    return {read for read in READS if before[read] != after[read]}


@pytest.fixture
def projected(db_session: Session, operational_project: Project) -> dict[str, uuid.UUID]:
    """A projected record: its profile, its entity contribution, a relationship-join
    contribution of the same source row, and the run that projected them."""

    project = operational_project
    task = _task(db_session, project, "Projected task")
    with owner_role(db_session):
        datatable = DataTable(
            tenant_id=project.tenant_id,
            project_id=project.id,
            display_name="Projected source",
            pg_table_name=f"data_{project.id.hex[:8]}_projected_source",
            row_count=1,
        )
        mapping = TabularOntologyMapping(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=datatable.id,
            name="Projected tasks",
            schema_fingerprint="schema",
            mapping_config={"entity_type": "review_task"},
        )
        db_session.add_all([datatable, mapping])
        db_session.flush()
        materializations = [
            TabularOntologyMaterializationRun(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=datatable.id,
                mapping_id=mapping.id,
                schema_fingerprint="schema",
                status="completed",
            )
            for _ in range(2)
        ]
        run = OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            status="running",
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=datatable.id,
            projector_id="tabular-entities:test",
            write_scope="test",
        )
        db_session.add_all([*materializations, run])
        db_session.flush()
        contributions = [
            EntityTabularContribution(
                tenant_id=project.tenant_id,
                project_id=project.id,
                datatable_id=datatable.id,
                mapping_id=mapping.id,
                materialization_run_id=materializations[0].id,
                entity_id=entity_id,
                row_key=row_key,
                source_columns={},
                identity_values={"source_id": "row-1"},
            )
            for entity_id, row_key in ((task.id, "row-1"), (None, "join-1"))
        ]
        db_session.add_all(
            [
                *contributions,
                EntityProfile(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    entity_id=task.id,
                    display_name="Projected task",
                    source_fingerprint="source-v1",
                ),
            ]
        )
        db_session.flush()
    db_session.commit()
    return {
        "entity": task.id,
        "run": run.id,
        "rerun": materializations[1].id,
        "linked": contributions[0].id,
        "join": contributions[1].id,
    }


def test_a_projection_rewrite_moves_only_the_reads_that_observe_it(
    db_session: Session, operational_project: Project, projected: dict[str, uuid.UUID]
) -> None:
    project = operational_project

    def after(statement: str) -> dict[str, str]:
        return _fences_after(db_session, project, statement, **projected)

    start = after("SELECT 1")
    # A re-projection of the same content: new run, stamps and join rows only.
    stamped = after(
        "UPDATE entity_profiles SET updated_at = now(), projection_run_id = :run"
        " WHERE entity_id = :entity"
    )
    progressed = after(
        "UPDATE ontology_projection_runs SET status = 'completed', completed_at = now(),"
        " entity_count = 1, updated_at = now() WHERE id = :run"
    )
    restamped = after(
        "UPDATE entity_tabular_contributions SET materialization_run_id = :rerun,"
        " projection_run_id = :run, updated_at = now() WHERE id IN (:linked, :join)"
    )
    rejoined = after(
        "INSERT INTO entity_tabular_contributions SELECT * FROM jsonb_populate_record("
        "NULL::entity_tabular_contributions, (SELECT to_jsonb(c) || jsonb_build_object("
        "'id', gen_random_uuid(), 'row_key', 'join-2') FROM entity_tabular_contributions c"
        " WHERE c.id = :join))"
    )
    unjoined = after("DELETE FROM entity_tabular_contributions WHERE id = :join")

    assert _moved(start, stamped) == set()
    assert _moved(stamped, progressed) == set()
    assert _moved(progressed, restamped) == set()
    assert _moved(restamped, rejoined) == set()
    assert _moved(rejoined, unjoined) == set()

    # Freshness is shown only where a profile is attached: the full entity page.
    staled = after(
        "UPDATE entity_profiles SET freshness_status = 'stale' WHERE entity_id = :entity"
    )
    materialized = after(
        "UPDATE entity_profiles SET materialized_at = now() WHERE entity_id = :entity"
    )
    assert _moved(unjoined, staled) == {PAGE}
    assert _moved(staled, materialized) == {PAGE}

    # Everything a read can observe moves every read that observes it.
    rekeyed = after("UPDATE entity_tabular_contributions SET row_key = 'row-2' WHERE id = :linked")
    renamed = after(
        "UPDATE entity_profiles SET display_name = 'Renamed task' WHERE entity_id = :entity"
    )
    rescoped = after("UPDATE ontology_projection_runs SET write_scope = 'another' WHERE id = :run")
    reprojected = after(
        "INSERT INTO ontology_projection_runs SELECT * FROM jsonb_populate_record("
        "NULL::ontology_projection_runs, (SELECT to_jsonb(r) || jsonb_build_object("
        "'id', gen_random_uuid()) FROM ontology_projection_runs r WHERE r.id = :run))"
    )
    assert _moved(materialized, rekeyed) == set(READS)
    assert _moved(rekeyed, renamed) == set(READS)
    assert _moved(renamed, rescoped) == set(READS)
    assert _moved(rescoped, reprojected) == set(READS)


def test_an_entity_contribution_appearing_moves_every_read(
    db_session: Session, operational_project: Project, projected: dict[str, uuid.UUID]
) -> None:
    start = _fences_after(db_session, operational_project, "SELECT 1")
    linked = _fences_after(
        db_session,
        operational_project,
        "UPDATE entity_tabular_contributions SET entity_id = :entity WHERE id = :join",
        **projected,
    )

    assert _moved(start, linked) == set(READS)


def test_the_unread_contribution_rows_are_the_ones_no_read_can_match() -> None:
    """Migration 0911 leaves unjournaled the contribution rows with no entity or with a
    relationship. That holds only while the one cached read of contributions matches
    on an entity and no relationship; changing that query must revisit the rule."""

    shape = " ".join(bundle_source_row_exists_sql("b", project=":p", tenant=":t").split())

    assert "FROM entity_tabular_contributions source_row" in shape
    assert "source_row.entity_id=b.source_entity_id" in shape
    assert "source_row.relationship_id IS NULL" in shape
