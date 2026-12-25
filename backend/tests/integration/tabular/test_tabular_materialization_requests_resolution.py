"""A real tabular materialization requests resolution and records what it did.

Runs the full projection chain (no monkeypatched runner) and reads the
``entity_resolution`` stage the materialization wrote to its projection run.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_PENDING,
    EntityResolutionRun,
)
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.identity_resolution.runs.automatic_runs import (
    SKIP_NO_CHANGED_ENTITIES,
    SKIP_OPERATIONAL_TYPE,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    REQUESTED_METADATA_KEY,
)
from backend.tests.integration.tabular.test_tabular_time_series_relationships import (
    _install_native_sql_helpers,  # noqa: F401
)
from backend.tests.unit.tabular.test_tabular_materialization_resume import (
    _ROWS,
    _FencedCheckpoint,
    _mapping_fixture,
    _materialize,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("native_scratch_for_small_tests")]


def _resolution_stage(session: Session, run: TabularOntologyMaterializationRun) -> dict[str, Any]:
    projection = session.scalars(
        select(OntologyProjectionRun).where(
            OntologyProjectionRun.metadata_json["tabular_materialization_run_id"].astext
            == str(run.id)
        )
    ).one()
    return dict(projection.stage_statuses["entity_resolution"])


def _refresh(session: Session, table: Any, mapping: Any, rows: list[dict[str, Any]]) -> Any:
    run = _materialize(
        session, table=table, mapping=mapping, rows=rows, checkpoint=_FencedCheckpoint(session)
    )
    session.commit()
    assert run.status == "completed", run.failures
    return run


def _resolution_runs(session: Session, project: Project) -> list[EntityResolutionRun]:
    return list(
        session.exec(
            select(EntityResolutionRun).where(col(EntityResolutionRun.project_id) == project.id)
        ).all()
    )


def test_a_refresh_that_writes_entities_requests_a_resolution_run(
    db_session: Session, project: Project
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-auto-resolve")

    run = _refresh(db_session, table, mapping, _ROWS)

    stage = _resolution_stage(db_session, run)
    assert stage["status"] == "completed"
    details = stage["details"]
    assert details["outcome"] == "enqueued"
    assert details["changed_entities"] == len(_ROWS)
    (requested,) = _resolution_runs(db_session, project)
    assert str(requested.id) == details["resolution_run_id"]
    assert requested.status == RESOLUTION_RUN_PENDING
    assert requested.entity_type_name == mapping.mapping_config["entity_type"]
    trigger = requested.metadata_json[REQUESTED_METADATA_KEY]["trigger"]
    assert trigger == {
        "kind": "tabular_materialization",
        "materialization_run_id": str(run.id),
        "mapping_id": str(mapping.id),
    }


def test_a_second_refresh_with_changes_joins_the_waiting_request(
    db_session: Session, project: Project
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-auto-coalesce")
    first = _refresh(db_session, table, mapping, _ROWS)
    changed_rows = [{**row, "role": f"{row['role']}-renamed"} for row in _ROWS]

    second = _refresh(db_session, table, mapping, changed_rows)

    first_details = _resolution_stage(db_session, first)["details"]
    second_details = _resolution_stage(db_session, second)["details"]
    assert second_details["outcome"] == "coalesced"
    assert second_details["resolution_run_id"] == first_details["resolution_run_id"]
    assert len(_resolution_runs(db_session, project)) == 1


def test_a_refresh_that_changed_nothing_records_why_it_skipped(
    db_session: Session, project: Project
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-auto-unchanged")
    _refresh(db_session, table, mapping, _ROWS)

    unchanged = _refresh(db_session, table, mapping, _ROWS)

    stage = _resolution_stage(db_session, unchanged)
    assert stage["status"] == "skipped"
    assert stage["details"]["reason"] == SKIP_NO_CHANGED_ENTITIES


def test_a_refresh_of_an_operational_type_never_requests_resolution(
    db_session: Session, project: Project
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-auto-operational")
    definition = db_session.exec(
        select(EntityTypeDefinition).where(
            col(EntityTypeDefinition.name) == mapping.mapping_config["entity_type"]
        )
    ).one()
    definition.stratum = "operational"
    db_session.add(definition)
    db_session.commit()

    run = _refresh(db_session, table, mapping, _ROWS)

    stage = _resolution_stage(db_session, run)
    assert stage["status"] == "skipped"
    assert stage["details"]["reason"] == SKIP_OPERATIONAL_TYPE
    assert _resolution_runs(db_session, project) == []
