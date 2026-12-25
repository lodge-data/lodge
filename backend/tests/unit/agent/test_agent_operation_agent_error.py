"""A run whose agent stopped on an error says what the error was.

The receipt reader's model hit its usage limit, and the run failed as "its
agent never called report_operation_result", which reads as a code bug.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.operations.agent_execution import execute_operation_agent_task
from backend.tests.unit.agent.test_agent_task_effect_timing import _agent_run

pytestmark = pytest.mark.unit

QUOTA = 'RuntimeError: Responses WebSocket error: {"message": "The usage limit has been reached"}'


def test_the_agents_error_is_the_runs_error(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    _operation, target, run = _agent_run(db_session, project, admin_user.id, monkeypatch)
    target.properties = {"vendor_name": "Known already"}
    db_session.add(target)
    db_session.commit()

    def stopped(session, *, run, operation_type, sink):
        return {"final_text": "", "events": [{"type": "error", "detail": QUOTA}]}

    monkeypatch.setattr(
        "backend.modules.ontology.operations.agent_invocation.invoke_agent_task_for_operation",
        stopped,
    )
    execute_operation_agent_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(target)
    db_session.refresh(run)

    assert run.status == "failed"
    assert "stopped on an error" in (run.error or "")
    assert "usage limit has been reached" in (run.error or "")
    assert target.properties == {"vendor_name": "Known already"}
