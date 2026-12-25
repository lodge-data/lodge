from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest

import backend.modules.managed_pipelines.enrichment_runtime as enrichment_runtime
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.graph.execution import ExecutionNode


class _CommitExpiringSession:
    def __init__(self, run_node: ManagedPipelineRunNode) -> None:
        self.run_node = run_node

    def add(self, _obj: Any) -> None:
        pass

    def flush(self) -> None:
        pass

    def commit(self) -> None:
        # Simulate SQLAlchemy expiring ORM attributes at the persistence
        # boundary. The runtime must not read this changed value afterward.
        self.run_node.run_id = uuid.uuid4()


def _run_node(node_key: str, node_type: str) -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key=node_key,
        node_type=node_type,
    )


def test_geocode_cancellation_does_not_read_expired_run_node_after_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_node = _run_node("geocode", ManagedPipelineNodeType.GEOCODE.value)
    expected_run_id = run_node.run_id
    upstream = _run_node("rows", ManagedPipelineNodeType.ONTOLOGY_QUERY.value)
    upstream.output_assets = [
        {
            "asset_kind": "primitive_asset_bundle",
            "role": "ontology_entities",
            "rows": [{"address": "Chicago"}],
            "row_count": 1,
        }
    ]
    definition_node = ExecutionNode(
        node_key="geocode",
        node_type=ManagedPipelineNodeType.GEOCODE.value,
        config={},
        dependencies=[{"node_key": "rows"}],
        enabled=True,
    )
    checked_run_ids: list[uuid.UUID] = []

    def cancellation_requested(run_id: uuid.UUID) -> bool:
        checked_run_ids.append(run_id)
        return True

    monkeypatch.setattr(
        enrichment_runtime,
        "is_run_cancel_requested",
        cancellation_requested,
    )
    monkeypatch.setattr(
        enrichment_runtime,
        "upstream_output_rows",
        lambda *_args, **_kwargs: [{"address": "Chicago"}],
    )

    def cancel_during_geocoding(*_args: Any, should_cancel, **_kwargs: Any) -> None:
        assert should_cancel()
        raise enrichment_runtime.GeocodingCancelled()

    monkeypatch.setattr(
        enrichment_runtime,
        "resolve_geocoding_queries",
        cancel_during_geocoding,
    )

    with pytest.raises(ManagedPipelineValidationError, match="cancelled by operator"):
        enrichment_runtime.dispatch_enrichment_node(
            _CommitExpiringSession(run_node),  # type: ignore[arg-type]
            definition_node=definition_node,
            run_node=run_node,
            run_nodes={"rows": upstream},
            now=datetime.now(timezone.utc),
        )

    assert checked_run_ids == [expected_run_id]
