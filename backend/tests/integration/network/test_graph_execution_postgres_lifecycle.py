"""PostgreSQL behavior for the graph deadline connection scope."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.materialization_events import (
    mark_materialization_event_recorded,
    materialization_event_is_recorded,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.runtime import deadline as deadline_module
from backend.modules.asset_graph.runtime.deadline import (
    GraphExecutionDeadline,
    graph_execution_scope,
    graph_sql_stage,
)


def test_graph_deadline_rebinds_after_commit(db_session: Session) -> None:
    deadline = GraphExecutionDeadline.from_now(seconds=30)
    with graph_execution_scope(db_session, deadline):
        before = int(
            db_session.exec(text("SELECT current_setting('statement_timeout')")).one()[0][:-2]
        )
        db_session.commit()
        after = int(
            db_session.exec(text("SELECT current_setting('statement_timeout')")).one()[0][:-2]
        )
    assert before > 0
    assert after > 0
    assert after <= before


def test_graph_scope_scrubs_returned_connection_markers(db_session: Session) -> None:
    deadline = GraphExecutionDeadline.from_now(seconds=30)
    with graph_execution_scope(db_session, deadline):
        connection = db_session.connection()
        assert connection.info[deadline_module._DEADLINE_KEY] is deadline
        db_session.commit()
        assert deadline_module._DEADLINE_KEY not in connection.info
        assert deadline_module._PROGRESS_KEY not in connection.info
        assert deadline_module._SESSION_KEY not in connection.info


def test_materialization_event_resume_marker_is_exact(
    db_session: Session,
    project: Project,
) -> None:
    projection = NetworkGraphProjection(
        project_id=project.id,
        tenant_id=project.tenant_id,
        graph_signature="sig-a",
    )
    assert not materialization_event_is_recorded(projection, "sig-a")
    mark_materialization_event_recorded(projection, "sig-a")
    assert materialization_event_is_recorded(projection, "sig-a")
    assert not materialization_event_is_recorded(projection, "sig-b")


def test_a_pathological_statement_fails_at_the_cap_and_names_its_stage(
    db_session: Session,
    monkeypatch,
) -> None:
    """The cap, not the run budget, bounds one statement -- and it says which.

    With an hour of budget left the old hook handed each statement the whole
    hour, so a single bad plan consumed the run and the attempt reported only
    "graph execution deadline exceeded" with no stage.
    """

    monkeypatch.setattr(deadline_module, "GRAPH_STATEMENT_TIMEOUT_MS", 50)
    deadline = GraphExecutionDeadline.from_now(seconds=3600)
    with pytest.raises(deadline_module.GraphStatementTimeout) as failure:
        with graph_execution_scope(db_session, deadline):
            applied = int(
                db_session.exec(text("SELECT current_setting('statement_timeout')")).one()[0][:-2]
            )
            assert applied == 50
            with graph_sql_stage("layout_write_positions"):
                db_session.exec(text("SELECT pg_sleep(5)"))
    db_session.rollback()
    assert deadline.remaining_seconds() > 0
    assert "layout_write_positions" in str(failure.value)
    assert "pg_sleep" in str(failure.value)
