"""Worker execution must use the branch that owns its operation run."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.modules.ontology.operations import execution_worker


@pytest.mark.parametrize("foreign_record", ["run", "execution"])
def test_execution_rejects_a_record_from_another_branch(monkeypatch, foreign_record):
    execution_id = uuid.uuid4()
    run_id = uuid.uuid4()
    execution = SimpleNamespace(operation_run_id=run_id)
    run = SimpleNamespace(id=run_id)
    session = Mock()
    session.get.side_effect = [execution, run]
    monkeypatch.setattr(execution_worker, "apply_run_timeouts", lambda *_args: None)
    branch_id = uuid.uuid4()
    foreign = run if foreign_record == "run" else execution
    monkeypatch.setattr(
        execution_worker,
        "owner_of",
        lambda row, _session: None if row is foreign else branch_id,
    )
    monkeypatch.setattr(execution_worker, "current_project_branch_id", lambda: branch_id)

    with pytest.raises(RuntimeError, match="outside the active project branch"):
        execution_worker.execute_claimed_operation(
            session,
            execution_id=execution_id,
            lease_token=uuid.uuid4(),
            lease_check=lambda: None,
            prepare_terminalization=lambda: None,
        )
