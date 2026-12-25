"""Time-series publications reach Main through a full merge, one mapping at a time.

Each scenario builds a branch, commits it and merges it through the worker
path, then reads Main through the one visibility rule (``main_owned_sql``): a
merged branch's rows are Main by membership, so their label is not asserted.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
    EntityTimeSeriesSourceRefCoverage,
)
from backend.tests.integration.branches.branch_merge_helpers import (
    commit_everything,
    edit_main_entity,
    graph_entity,
    materialization_run,
    merge,
    new_branch,
    raw_label,
    stats_mapping,
)

pytestmark = pytest.mark.integration

FINGERPRINT = "f" * 64
OLD_FINGERPRINT = "e" * 64


def _publication(
    project: Project,
    branch: ProjectBranch,
    table: DataTable,
    mapping: TabularOntologyMapping,
    run: TabularOntologyMaterializationRun,
    sources: list[tuple[Entity, str, dict[str, str]]],
) -> list[Any]:
    """A complete branch publication of ``mapping``: definition, sources and coverage."""

    labelled = {
        "tenant_id": project.tenant_id,
        "project_id": project.id,
        "project_branch_id": branch.id,
        "mapping_id": mapping.id,
        "definition_fingerprint": FINGERPRINT,
    }
    return [
        EntityTimeSeriesPropertyDefinition(
            **labelled,
            property_name="points",
            timestamp_column="game_date",
            value_column="points",
            value_type="number",
        ),
        *(
            EntityTimeSeriesSourceRef(
                **labelled,
                entity_id=entity.id,
                datatable_id=table.id,
                identity_filter_key=key,
                identity_filter=identity,
            )
            for entity, key, identity in sources
        ),
        EntityTimeSeriesSourceRefCoverage(
            **labelled,
            materialization_run_id=run.id,
            source_count=len(sources),
            definition_count=1,
        ),
    ]


def _main_rows(session: Session, table: str, mapping: TabularOntologyMapping) -> list[Any]:
    return list(
        session.execute(
            text(
                f"SELECT * FROM {table} row WHERE row.mapping_id = :mapping "
                f"AND {main_owned_sql('row', table=table)}"
            ),
            {"mapping": mapping.id},
        )
    )


def test_a_complete_publication_replaces_main_and_promotes_its_run(
    db_session: Session, project: Project
) -> None:
    table, mapping = stats_mapping(db_session, project)
    main_entity = graph_entity(project, "Old Main")
    db_session.add(main_entity)
    db_session.flush()
    db_session.add_all(
        [
            EntityTimeSeriesPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                mapping_id=mapping.id,
                definition_fingerprint=OLD_FINGERPRINT,
                property_name="stale_points",
                timestamp_column="old_date",
                value_column="old_points",
                value_type="number",
            ),
            EntityTimeSeriesSourceRef(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=main_entity.id,
                mapping_id=mapping.id,
                datatable_id=table.id,
                definition_fingerprint=OLD_FINGERPRINT,
                identity_filter_key="old",
                identity_filter={"team": "old"},
            ),
        ]
    )
    db_session.commit()
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        branch_entity = graph_entity(project, "Branch", project_branch_id=branch.id)
        run = materialization_run(project, branch, table, mapping)
        db_session.add_all([branch_entity, run])
        db_session.flush()
        db_session.add_all(
            _publication(
                project, branch, table, mapping, run, [(branch_entity, "branch", {"t": "b"})]
            )
        )
        db_session.commit()
        commit_everything(db_session, branch)

    report = merge(db_session, branch)

    assert report["entity_facts"]["timeseries_materialization_runs"] == 1
    sources = _main_rows(db_session, "entity_timeseries_source_refs", mapping)
    assert [(row.entity_id, row.identity_filter_key) for row in sources] == [
        (branch_entity.id, "branch")
    ]
    definitions = _main_rows(db_session, "entity_timeseries_property_definitions", mapping)
    assert [row.definition_fingerprint for row in definitions] == [FINGERPRINT]
    assert len(_main_rows(db_session, "entity_timeseries_source_ref_coverage", mapping)) == 1
    assert raw_label(db_session, "tabular_ontology_materialization_runs", run.id) is None


def test_a_publication_on_a_working_copy_moves_to_the_main_row(
    db_session: Session, project: Project
) -> None:
    """A copy-on-write-only branch still publishes; the logical row's source wins its key."""

    table, mapping = stats_mapping(db_session, project)
    logical = graph_entity(project, "Logical")
    db_session.add(logical)
    db_session.commit()
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        physical = edit_main_entity(db_session, logical, tier="gold")
        run = materialization_run(project, branch, table, mapping)
        db_session.add(run)
        db_session.flush()
        db_session.add_all(
            _publication(
                project,
                branch,
                table,
                mapping,
                run,
                [
                    (physical, "team:T1", {"team": "T1"}),
                    (logical, "team:T1", {"team": "logical"}),
                ],
            )
        )
        db_session.commit()
        commit_everything(db_session, branch)

    merge(db_session, branch)

    sources = _main_rows(db_session, "entity_timeseries_source_refs", mapping)
    assert [(row.entity_id, row.identity_filter) for row in sources] == [
        (logical.id, {"team": "logical"})
    ]
    assert db_session.get(Entity, logical.id).properties == {"tier": "gold"}


def test_an_unpublished_source_stays_off_main(db_session: Session, project: Project) -> None:
    """Staged source rows without a coverage marker do not merge."""

    table, mapping = stats_mapping(db_session, project)
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        entity = graph_entity(project, "Staged only", project_branch_id=branch.id)
        db_session.add(entity)
        db_session.flush()
        source = EntityTimeSeriesSourceRef(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_id=entity.id,
            mapping_id=mapping.id,
            datatable_id=table.id,
            definition_fingerprint=FINGERPRINT,
            identity_filter_key="staged",
            identity_filter={"team": "staged"},
        )
        db_session.add(source)
        db_session.commit()
        entity_id, source_id = entity.id, source.id
        commit_everything(db_session, branch)

    report = merge(db_session, branch)

    assert db_session.get(Entity, entity_id) is not None
    assert _main_rows(db_session, "entity_timeseries_source_refs", mapping) == []
    residual = uuid.UUID(report["membership"]["residual_branch_id"])
    assert raw_label(db_session, "entity_timeseries_source_refs", source_id) == residual


def test_a_publication_labelled_with_the_branch_in_another_project_stays_off_main(
    db_session: Session, project: Project
) -> None:
    """A malformed foreign-project publication cannot ride another project's merge."""

    foreign = Project(tenant_id=project.tenant_id, owner_id=project.owner_id, name="Foreign")
    db_session.add(foreign)
    db_session.flush()
    table, mapping = stats_mapping(db_session, foreign)
    foreign_entity = graph_entity(foreign, "Foreign entity")
    db_session.add(foreign_entity)
    db_session.commit()
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        committed = graph_entity(project, "Committed", project_branch_id=branch.id)
        db_session.add(committed)
        db_session.flush()
        run = materialization_run(foreign, branch, table, mapping)
        db_session.add(run)
        db_session.flush()
        rows = _publication(
            foreign, branch, table, mapping, run, [(foreign_entity, "foreign", {"id": "f"})]
        )
        db_session.add_all(rows)
        db_session.commit()
        run_id = run.id
        commit_everything(db_session, branch)

    merge(db_session, branch)

    for name in (
        "entity_timeseries_source_refs",
        "entity_timeseries_property_definitions",
        "entity_timeseries_source_ref_coverage",
    ):
        assert _main_rows(db_session, name, mapping) == [], name
    assert raw_label(db_session, "tabular_ontology_materialization_runs", run_id) == branch.id
