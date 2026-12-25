"""Slow row windows shrink, every window commits, and a crash resumes exactly.

A materialization holds its row locks and the project access fence until each
window's fenced commit. These tests drive the real chain with a write window
whose every batch looks slow, so the run commits one small window at a time
while the fixed cap (``DEFAULT_ROW_WRITE_BATCH_SIZE``) stays at production size.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.models.knowledge.entities import EntityRelationship
from backend.models.tables.tabular_ontology import (
    TabularMaterializationRunCursor,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization import write_window
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _seed_ontology,
)
from backend.tests.support.row_stream_helpers import fake_open_row_stream_by_table

pytestmark = pytest.mark.integration

_SOURCE_ROWS = [
    {"source_id": f"s{index}", "target_id": f"t{index % 2}", "name": f"Source {index}"}
    for index in range(5)
]
_TARGET_ROWS = [{"target_id": f"t{index}", "name": f"Target {index}"} for index in range(2)]


class _WorkerKilled(RuntimeError):
    pass


class _KillBeforeSecondRowWindowCommit:
    """Commit like the worker's checkpoint, but die before the second row window."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.row_windows = 0

    def __call__(self) -> None:
        cursor = self.session.scalars(select(TabularMaterializationRunCursor)).first()
        if cursor is not None and cursor.rows_committed > 0:
            if self.row_windows == 1:
                raise _WorkerKilled("killed before the second row-window commit")
            self.row_windows += 1
        self.session.commit()


def _setup(db_session: Session, project: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    monkeypatch.setattr(write_window, "FIRST_WINDOW_ROWS", 2)
    # Every window outlasts its budget, so each later window holds one row.
    monkeypatch.setattr(write_window, "WINDOW_TARGET_SECONDS", 1e-9)
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["window_source", "window_target"],
        relationship_types=[("window_source_target", "window_source", "window_target")],
    )
    target_table = _datatable(
        db_session,
        project,
        name="Window targets",
        columns=_columns("target_id", "name"),
        pk_columns=["target_id"],
        row_count=len(_TARGET_ROWS),
    )
    target_mapping = _mapping(
        db_session,
        target_table,
        entity_type="window_target",
        identity_columns=["target_id"],
        name_column="name",
    )
    source_table = _datatable(
        db_session,
        project,
        name="Window sources",
        columns=_columns("source_id", "target_id", "name"),
        pk_columns=["source_id"],
        row_count=len(_SOURCE_ROWS),
    )
    source_mapping = _mapping(
        db_session,
        source_table,
        entity_type="window_source",
        identity_columns=["source_id"],
        name_column="name",
        relationship_mappings=[
            {
                "source_columns": ["target_id"],
                "target_identity_columns": ["target_id"],
                "target_mapping_id": str(target_mapping.id),
                "target_entity_type": "window_target",
                "relationship_type": "window_source_target",
            }
        ],
    )
    monkeypatch.setattr(
        tabular_mapping,
        "open_row_stream",
        fake_open_row_stream_by_table(
            {target_table.id: _TARGET_ROWS, source_table.id: _SOURCE_ROWS}
        ),
    )
    tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=target_mapping,
        datatable=target_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        phase_checkpoint=db_session.commit,
    )
    db_session.commit()
    return source_table, source_mapping


def _relationship_count(db_session: Session, project: Any, source_table: Any) -> int:
    return int(
        db_session.scalar(
            select(func.count())
            .select_from(EntityRelationship)
            .where(
                col(EntityRelationship.project_id) == project.id,
                col(EntityRelationship.source_asset_id) == source_table.id,
                col(EntityRelationship.relationship_type) == "window_source_target",
            )
        )
        or 0
    )


def test_slow_windows_commit_one_window_at_a_time(
    db_session: Session,
    project: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_table, source_mapping = _setup(db_session, project, monkeypatch)

    run = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=source_mapping,
        datatable=source_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        phase_checkpoint=db_session.commit,
    )
    db_session.commit()

    assert run.status == "completed", run.failures
    assert run.entity_count == len(_SOURCE_ROWS)
    assert _relationship_count(db_session, project, source_table) == len(_SOURCE_ROWS)
    # Windows of 2, 1, 1 and 1 rows: one fenced drain per window.
    assert run.execution_options["stage_timings"]["calls"]["materialize_rows.drain"] == 4


def test_crash_between_small_windows_resumes_from_the_committed_prefix(
    db_session: Session,
    project: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_table, source_mapping = _setup(db_session, project, monkeypatch)

    with pytest.raises(_WorkerKilled):
        tabular_mapping.materialize_tabular_ontology_mapping(
            db_session,
            mapping=source_mapping,
            datatable=source_table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            phase_checkpoint=_KillBeforeSecondRowWindowCommit(db_session),
        )
    db_session.rollback()
    source_run = db_session.scalars(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == source_mapping.id
        )
    ).one()
    cursor = db_session.get(TabularMaterializationRunCursor, source_run.id)
    assert cursor is not None and cursor.rows_committed == 2

    completed = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=source_mapping,
        datatable=source_table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        existing_run=source_run,
        phase_checkpoint=db_session.commit,
    )
    db_session.commit()

    assert completed.status == "completed", completed.failures
    assert completed.entity_count == len(_SOURCE_ROWS)
    assert _relationship_count(db_session, project, source_table) == len(_SOURCE_ROWS)
