"""Tests for schema_drift + emit_drift_event_if_drifted."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.schema_history import (
    emit_drift_event_if_drifted,
    schema_drift,
)

pytestmark = pytest.mark.unit


def _table(
    session: Session,
    project: Project,
    *,
    columns: list[dict] | None = None,
    expected: list[dict] | None = None,
) -> DataTable:
    t = DataTable(
        project_id=project.id,
        display_name="t",
        pg_table_name=f"t_{uuid.uuid4().hex[:6]}",
        columns=columns or [{"name": "a", "type": "int"}],
        expected_schema=expected,
        row_count=0,
    )
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


class TestSchemaDrift:
    def test_no_expected_returns_none(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project)
        assert schema_drift(t) is None

    def test_matches_expected_is_empty_diff(self, db_session: Session, project: Project) -> None:
        cols = [{"name": "a", "type": "int"}]
        t = _table(db_session, project, columns=cols, expected=cols)
        diff = schema_drift(t)
        assert diff is not None
        assert diff.is_empty is True

    def test_added_column_surfaces(self, db_session: Session, project: Project) -> None:
        t = _table(
            db_session,
            project,
            columns=[{"name": "a", "type": "int"}, {"name": "b", "type": "text"}],
            expected=[{"name": "a", "type": "int"}],
        )
        diff = schema_drift(t)
        assert diff is not None
        assert diff.added == [{"name": "b", "type": "text"}]


class TestEmitDriftEvent:
    def test_emits_on_drift(self, db_session: Session, project: Project) -> None:
        t = _table(
            db_session,
            project,
            columns=[{"name": "a", "type": "int"}],
            expected=[{"name": "a", "type": "int"}, {"name": "b", "type": "text"}],
        )
        # Observed is missing ``b`` vs expected → removed column.
        diff = emit_drift_event_if_drifted(
            db_session, table=t, observed_schema=[{"name": "a", "type": "int"}]
        )
        db_session.commit()

        assert diff is not None
        assert diff.removed == [{"name": "b", "type": "text"}]

        events = list(
            db_session.scalars(
                select(DomainEvent).where(DomainEvent.verb == "datatable.schema.drift")
            ).all()
        )
        assert len(events) == 1
        assert events[0].asset_id == t.id
        assert events[0].payload["removed"] == [{"name": "b", "type": "text"}]

    def test_no_expected_is_noop(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project)
        diff = emit_drift_event_if_drifted(
            db_session,
            table=t,
            observed_schema=[{"name": "different", "type": "int"}],
        )
        db_session.commit()
        assert diff is None
        assert (
            db_session.scalars(
                select(DomainEvent).where(DomainEvent.verb == "datatable.schema.drift")
            ).first()
            is None
        )

    def test_matching_observed_is_noop(self, db_session: Session, project: Project) -> None:
        cols = [{"name": "a", "type": "int"}]
        t = _table(db_session, project, columns=cols, expected=cols)
        diff = emit_drift_event_if_drifted(db_session, table=t, observed_schema=cols)
        db_session.commit()
        assert diff is None
