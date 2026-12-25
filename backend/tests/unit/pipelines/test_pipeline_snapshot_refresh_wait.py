"""A saved receipt refused while access refreshes waits; refused otherwise, it fails."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import DBAPIError

from backend.models.pipelines import ManagedPipelineRun
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineAccessRefreshing,
    ManagedPipelineSnapshotRefused,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.runtime import snapshot_access
from backend.modules.managed_pipelines.runtime import snapshot_capture as capture

_SOURCE = {"asset_kind": "datatable", "asset_id": str(uuid.uuid4())}
_UPSTREAM = {"asset_kind": "datatable", "asset_id": str(uuid.uuid4()), "role": "transform_output"}
_RECEIPT = {
    "snapshot": {
        "receipt_id": str(uuid.uuid4()),
        "run_id": str(uuid.uuid4()),
        "node_id": str(uuid.uuid4()),
        "digest": "d",
    }
}


def _node(node_key: str, **values) -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        node_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key=node_key,
        node_type="transform_run",
        **values,
    )


def _refused(*_args, **_kwargs):
    raise ManagedPipelineSnapshotRefused("The pipeline includes saved content you cannot read")


def _dispatch_context(monkeypatch, *, refreshing: bool):
    project = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())
    session = MagicMock()
    session.get.side_effect = lambda model, _id: (
        SimpleNamespace(id=uuid.uuid4()) if model is ManagedPipelineRun else None
    )
    asked = []

    def table_held(_session, tables):
        asked.append(list(tables))
        return refreshing

    monkeypatch.setattr(capture, "run_actor", lambda *_a: uuid.uuid4())
    monkeypatch.setattr(capture, "table_held", table_held)
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runtime.outbound_access.source_references",
        lambda *_a: [_SOURCE, _RECEIPT],
    )
    upstream = _node(
        "clean_athletes",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[_UPSTREAM],
    )
    return session, project, upstream, asked


@pytest.mark.parametrize("refreshing", [True, False])
def test_a_refused_input_receipt_waits_only_while_access_refreshes(monkeypatch, refreshing):
    session, project, upstream, asked = _dispatch_context(monkeypatch, refreshing=refreshing)
    monkeypatch.setattr(capture, "input_snapshot", lambda *_a: _RECEIPT)
    monkeypatch.setattr(capture, "require_snapshot_reference", _refused)
    node = _node("map_records", status=ManagedPipelineRunStatus.RUNNING.value)

    expected = ManagedPipelineAccessRefreshing if refreshing else ManagedPipelineSnapshotRefused
    with pytest.raises(expected):
        capture.seal_node_inputs(
            session,
            project=project,
            definition_node=SimpleNamespace(enabled=True, node_key="map_records"),
            run_node=node,
            run_nodes={"clean_athletes": upstream, "map_records": node},
        )
    assert asked == [sorted({_SOURCE["asset_id"], _UPSTREAM["asset_id"]})]


@pytest.mark.parametrize("refreshing", [True, False])
def test_a_refused_output_receipt_waits_only_while_access_refreshes(monkeypatch, refreshing):
    session, project, upstream, asked = _dispatch_context(monkeypatch, refreshing=refreshing)
    monkeypatch.setattr(capture, "input_snapshot", lambda *_a: None)
    monkeypatch.setattr(capture, "require_output_snapshot", _refused)

    @contextmanager
    def reader(*_args):
        yield session

    monkeypatch.setattr(capture, "actor_reader", reader)
    sealed = {**_UPSTREAM, capture.SNAPSHOT: {"receipt_id": str(uuid.uuid4())}}
    node = _node(
        "map_records",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[sealed],
    )

    expected = ManagedPipelineAccessRefreshing if refreshing else ManagedPipelineSnapshotRefused
    with pytest.raises(expected):
        capture.seal_node_outputs(
            session,
            project=project,
            definition_node=SimpleNamespace(enabled=True, node_key="map_records"),
            run_node=node,
            run_nodes={"clean_athletes": upstream, "map_records": node},
        )
    assert asked
    assert node.output_assets == [sealed]


@pytest.mark.parametrize("pgcode", ["42501", "55000"])
def test_an_access_refusal_of_a_receipt_is_a_snapshot_refusal(pgcode):
    session = MagicMock()
    session.scalar.side_effect = DBAPIError(
        "SELECT lodge_require_pipeline_snapshots(...)", {}, SimpleNamespace(pgcode=pgcode)
    )
    with pytest.raises(ManagedPipelineSnapshotRefused, match="saved content you cannot read"):
        snapshot_access.require_snapshot_references(
            session, uuid.uuid4(), [_RECEIPT], operation="read"
        )
    assert issubclass(ManagedPipelineSnapshotRefused, ManagedPipelineValidationError)
