"""Scheduled scratch cleanup yields to active property indexing."""

import pytest
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.tests.unit.tabular.test_tabular_materialization_scratch_reclamation import _run


@pytest.mark.parametrize("status", ["running_v2", "stalled_v2", "running", "stalled"])
def test_scheduled_reclamation_waits_for_property_index(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    from backend.core.ops.tasks.system import materialization_scratch_reclamation as task

    parent = _run(db_session, project, status="completed")
    child = TabularOntologyPropertyIndexRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        mapping_id=parent.mapping_id,
        materialization_run_id=parent.id,
        status=status,
    )
    db_session.add(child)
    db_session.commit()
    calls = []
    monkeypatch.setattr(
        task, "delete_terminal_scratch_batch", lambda session: calls.append(session) or 7
    )
    assert task.run_scheduled_materialization_scratch_reclamation(db_session) == 0
    assert calls == []
    child.status = "completed"
    db_session.add(child)
    db_session.commit()
    assert task.run_scheduled_materialization_scratch_reclamation(db_session) == 7
    assert calls == [db_session]
