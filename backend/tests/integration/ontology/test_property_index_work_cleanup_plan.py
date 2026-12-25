"""Property index work cleanup stays an indexed walk at production shape."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.owner_operations import analyze_table
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.property_index_work_cleanup import (
    _ELIGIBLE,
    _PAGE,
)
from backend.tests.unit.tabular.test_tabular_materialization_scratch_reclamation import _run

pytestmark = pytest.mark.integration


def _seed_production_shape(session: Session, project: Project) -> None:
    # One mapping with hundreds of protocol-v1 runs, two of them superseded:
    # the shape that made every step of the supersession walk filter them all.
    first = _run(session, project, status="completed")
    for index in range(400):
        options: dict = {"property_index_work": {"version": "1"}}
        if index in (10, 20):
            options["graph_refresh_after_property_index"] = {
                "state": "superseded",
                "superseded_by": str(uuid.uuid4()),
            }
        session.add(
            TabularOntologyMaterializationRun(
                tenant_id=first.tenant_id,
                project_id=first.project_id,
                datatable_id=first.datatable_id,
                mapping_id=first.mapping_id,
                schema_fingerprint=first.schema_fingerprint,
                status="completed",
                execution_options=options,
            )
        )
    session.flush()
    analyze_table(session, "tabular_ontology_materialization_runs")


def _plan(session: Session) -> str:
    return json.dumps(
        session.execute(
            text(f"EXPLAIN (FORMAT JSON) {_ELIGIBLE}{_PAGE} SELECT * FROM candidates"),
            {"batch_size": 5_000},
        ).scalar_one()
    )


def test_supersession_walk_looks_each_predecessor_up_by_index(
    db_session: Session, project: Project
) -> None:
    _seed_production_shape(db_session, project)

    assert "ix_tabular_ontology_runs_graph_refresh_superseded_by" in _plan(db_session)


def test_work_page_reads_each_satisfied_run_through_the_primary_key(
    db_session: Session, project: Project
) -> None:
    _seed_production_shape(db_session, project)
    db_session.execute(text("SET LOCAL enable_seqscan = off"))

    plan = _plan(db_session)

    # Work rows are reached one satisfied run at a time through the key ...
    assert "(materialization_run_id = satisfied.id)" in plan
    assert "tabular_property_index_work_entities_pkey" in plan
    # ... and no sort spans runs: only run ids, or one run's rows, are sorted.
    for keys in _sort_keys(json.loads(plan)):
        assert "work.materialization_run_id" not in keys, keys
        assert not ("satisfied.id" in keys and any(k.startswith("work.") for k in keys)), keys


def _sort_keys(value) -> list[list[str]]:
    if isinstance(value, dict):
        found = [value["Sort Key"]] if "Sort Key" in value else []
        return found + [keys for child in value.values() for keys in _sort_keys(child)]
    if isinstance(value, list):
        return [keys for child in value for keys in _sort_keys(child)]
    return []
