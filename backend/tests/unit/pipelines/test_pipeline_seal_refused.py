"""A seal refused inside the writing transaction holds; a later refusal fails."""

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import DBAPIError

from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineAccessRefreshing,
    ManagedPipelineSealRefused,
)
from backend.modules.managed_pipelines.runs import access_wait, node_dispatch
from backend.modules.managed_pipelines.runtime import snapshot_capture as capture

_DONE = datetime(2026, 11, 11, 19, 20, tzinfo=UTC)
_TABLE = {"asset_kind": "datatable", "asset_id": str(uuid.uuid4()), "role": "transform_output"}


def _succeeded() -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        node_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key="clean_athletes",
        node_type="transform_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        completed_at=_DONE,
        counts={"rows": 388},
        output_assets=[_TABLE],
    )


def _db_error(pgcode: str, message: str = "permission denied") -> DBAPIError:
    original = SimpleNamespace(pgcode=pgcode, diag=SimpleNamespace(message_primary=message))
    return DBAPIError("SELECT lodge_table_selection_head(...)", {}, original)


_APPLYING = "Input access classification is still applying"


def _evidence(monkeypatch, error: BaseException, *, refreshing: bool):
    project = SimpleNamespace(id=uuid.uuid4())
    table = SimpleNamespace(project_id=project.id, display_name="Acme athletes")
    account = SimpleNamespace(
        email="owner@example.com", display_name="Owner", tenant_id=None, is_admin=True
    )
    session = MagicMock()
    session.get.side_effect = lambda model, _id: table if model is capture.DataTable else account

    @contextmanager
    def refuse(*_args, **_kwargs):
        raise error
        yield

    monkeypatch.setattr(capture, "open_governed_table_selection", refuse)
    monkeypatch.setattr(capture, "table_held", lambda *_a: refreshing)
    return capture.table_evidence(
        session,
        project,
        uuid.uuid4(),
        [{"asset_kind": "datatable", "asset_id": _TABLE["asset_id"]}],
    )


def test_an_access_refusal_names_the_table(monkeypatch) -> None:
    with pytest.raises(
        ManagedPipelineSealRefused, match="runs as can no longer read Acme athletes"
    ):
        _evidence(monkeypatch, _db_error("42501"), refreshing=False)
    with pytest.raises(ManagedPipelineSealRefused):
        _evidence(
            monkeypatch, PermissionError("Selected columns are unavailable"), refreshing=False
        )


def test_a_refusal_while_access_refreshes_waits(monkeypatch) -> None:
    with pytest.raises(ManagedPipelineAccessRefreshing):
        _evidence(monkeypatch, _db_error("42501"), refreshing=True)


def test_a_classification_still_applying_waits(monkeypatch) -> None:
    # Whether or not the probe already shows the table as held.
    for refreshing in (False, True):
        with pytest.raises(ManagedPipelineAccessRefreshing):
            _evidence(monkeypatch, _db_error("55000", _APPLYING), refreshing=refreshing)


def test_another_prerequisite_error_is_not_a_wait(monkeypatch) -> None:
    with pytest.raises(DBAPIError):
        _evidence(
            monkeypatch, _db_error("55000", "operation type revision is frozen"), refreshing=False
        )


def test_other_database_errors_are_not_called_refusals(monkeypatch) -> None:
    with pytest.raises(DBAPIError):
        _evidence(monkeypatch, _db_error("40P01"), refreshing=False)


def test_a_refusal_in_the_writing_transaction_holds_the_step(monkeypatch) -> None:
    node = _succeeded()

    def refused(*_args, **_kwargs):
        raise ManagedPipelineSealRefused(
            "The person this pipeline runs as can no longer read Acme athletes"
        )

    monkeypatch.setattr(capture, "seal_node_outputs", refused)
    session = MagicMock()
    node_dispatch._seal_or_hold(session, {"run_node": node})
    session.begin_nested.return_value.rollback.assert_called_once()
    assert node.status == ManagedPipelineRunStatus.RUNNING.value
    assert node.counts["phase"] == access_wait.ACCESS_WAIT_PHASE
    assert node.output_assets == [_TABLE]


def test_a_refusal_on_the_later_seal_fails_the_step(monkeypatch) -> None:
    node = _succeeded()

    def refused(*_args, **_kwargs):
        raise ManagedPipelineSealRefused(
            "The person this pipeline runs as can no longer read Acme athletes"
        )

    monkeypatch.setattr(capture, "seal_node_outputs", refused)
    monkeypatch.setattr(node_dispatch, "_resolved_definition_node", lambda *a: a[-2])
    node_dispatch.seal_reconciled_outputs(
        MagicMock(),
        project=MagicMock(),
        run=MagicMock(),
        definition_nodes={"clean_athletes": MagicMock()},
        run_nodes={"clean_athletes": node},
        now=_DONE,
    )
    assert node.status == ManagedPipelineRunStatus.FAILED.value
    assert node.error_samples[0]["message"] == (
        "The person this pipeline runs as can no longer read Acme athletes"
    )
    assert node.output_assets == []
