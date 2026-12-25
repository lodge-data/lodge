from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.models.pipelines import ManagedPipelineRunNode, ManagedPipelineRunStatus
from backend.models.transforms import Transform, TransformKind
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runs.assets import (
    first_output_asset,
    output_assets,
    upstream_connector_id,
)
from backend.modules.managed_pipelines.runtime.inputs import (
    coerce_runtime_upstream_keys,
    runtime_input_name,
    runtime_transform_inputs,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError

pytestmark = pytest.mark.unit


def _run_node(
    node_key: str,
    *,
    output_assets_: list[Any],
) -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        tenant_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key=node_key,
        node_type="transform_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=output_assets_,
    )


def _definition_node(config: dict[str, object]) -> ExecutionNode:
    return ExecutionNode(
        node_key="downstream",
        node_type="transform_run",
        config=config,
        dependencies=[],
        enabled=True,
    )


def _transform(inputs: list[dict[str, object]]) -> Transform:
    return Transform(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        display_name="Transform",
        kind=TransformKind.SQL.value,
        inputs=inputs,
    )


def test_run_asset_lookup_filters_kind_role_and_connector_metadata() -> None:
    run_nodes = {
        "sync": _run_node(
            "sync",
            output_assets_=[
                {
                    "asset_kind": "ingestion_job",
                    "asset_id": "job-1",
                    "connector_id": "connector-1",
                },
                "malformed",
                {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "asset_id": "table-1",
                    "role": "primary",
                },
                {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "asset_id": "table-2",
                    "role": "secondary",
                },
            ],
        )
    }

    assert first_output_asset(
        run_nodes,
        "sync",
        asset_kind=AssetKind.DATATABLE.value,
        role="secondary",
    ) == {
        "asset_kind": AssetKind.DATATABLE.value,
        "asset_id": "table-2",
        "role": "secondary",
    }
    assert output_assets(run_nodes, "missing", asset_kind=AssetKind.DATATABLE.value) == []
    assert upstream_connector_id(run_nodes, "sync") == "connector-1"


def test_runtime_transform_inputs_match_static_ids_before_upstream_order() -> None:
    left_id = str(uuid.uuid4())
    right_id = str(uuid.uuid4())
    run_nodes = {
        "make_left": _run_node(
            "make_left",
            output_assets_=[
                {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "asset_id": left_id,
                    "role": "transform_output",
                }
            ],
        ),
        "make_right": _run_node(
            "make_right",
            output_assets_=[
                {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "asset_id": right_id,
                    "role": "transform_output",
                }
            ],
        ),
    }
    transform = _transform(
        [
            {"kind": AssetKind.DATATABLE.value, "id": left_id, "name": "left"},
            {"kind": AssetKind.DATATABLE.value, "id": right_id, "name": "right"},
            {"kind": "parameter", "name": "threshold", "value": 0.8},
        ]
    )
    definition_node = _definition_node(
        {"upstream_node_keys": ["make_right", "make_left"], "published_only": False}
    )

    assert runtime_transform_inputs(definition_node, transform, run_nodes) == [
        {"kind": AssetKind.DATATABLE.value, "id": right_id, "name": "right"},
        {"kind": AssetKind.DATATABLE.value, "id": left_id, "name": "left"},
        {"kind": "parameter", "name": "threshold", "value": 0.8},
    ]


def test_runtime_transform_input_bindings_ignore_config_slot_index() -> None:
    left_id = str(uuid.uuid4())
    right_id = str(uuid.uuid4())
    run_nodes = {
        "make_left": _run_node(
            "make_left",
            output_assets_=[
                {
                    "asset_kind": AssetKind.DATATABLE.value,
                    "asset_id": left_id,
                    "role": "transform_output",
                }
            ],
        )
    }
    transform = _transform(
        [
            {"kind": AssetKind.DATATABLE.value, "id": left_id, "name": "left"},
            {"kind": AssetKind.DATATABLE.value, "id": right_id, "name": "right"},
        ]
    )
    definition_node = _definition_node(
        {
            "input_bindings": [
                {
                    "upstream_node_key": "make_left",
                    "input_name": "left",
                    "asset_kind": AssetKind.DATATABLE.value,
                    "_slot_index": 1,
                }
            ]
        }
    )

    assert runtime_transform_inputs(definition_node, transform, run_nodes) == [
        {"kind": AssetKind.DATATABLE.value, "id": left_id, "name": "left"},
        {"kind": AssetKind.DATATABLE.value, "id": right_id, "name": "right"},
    ]


def test_runtime_document_input_uses_connector_query_when_documents_are_not_listed() -> None:
    run_nodes = {
        "sync_docs": _run_node(
            "sync_docs",
            output_assets_=[
                {
                    "asset_kind": "ingestion_job",
                    "asset_id": str(uuid.uuid4()),
                    "connector_id": "connector-1",
                }
            ],
        )
    }
    transform = _transform(
        [
            {
                "kind": AssetKind.DOCUMENT.value,
                "name": "source_docs",
                "where": {"mime_type": "application/pdf"},
            }
        ]
    )
    definition_node = _definition_node({"upstream_node_key": "sync_docs"})

    assert runtime_transform_inputs(definition_node, transform, run_nodes) == [
        {
            "kind": AssetKind.DOCUMENT.value,
            "name": "source_docs",
            "mode": "query",
            "where": {"mime_type": "application/pdf", "connector_id": "connector-1"},
        }
    ]


def test_runtime_contract_validation() -> None:
    assert coerce_runtime_upstream_keys(
        {"upstream_node_key": "a", "upstream_node_keys": ["a", "b"]}
    ) == ["a", "b"]
    with pytest.raises(ManagedPipelineValidationError, match="upstream_node_keys"):
        coerce_runtime_upstream_keys({"upstream_node_keys": ["ok", ""]})

    assert runtime_input_name("123 Bad Name!", 0) == "input_123_bad_name"


def test_a_reprocess_run_reads_every_connector_document_not_the_last_sync() -> None:
    run_nodes = {
        "sync_docs": _run_node(
            "sync_docs",
            output_assets_=[
                {
                    "asset_kind": "ingestion_job",
                    "asset_id": str(uuid.uuid4()),
                    "connector_id": "connector-1",
                },
                {"asset_kind": AssetKind.DOCUMENT.value, "asset_id": "changed-doc"},
            ],
        )
    }
    transform = _transform([{"kind": AssetKind.DOCUMENT.value, "name": "source_docs"}])
    definition_node = _definition_node({"upstream_node_key": "sync_docs"})

    changed_only = runtime_transform_inputs(definition_node, transform, run_nodes)
    everything = runtime_transform_inputs(
        definition_node, transform, run_nodes, all_connector_documents=True
    )

    assert changed_only[0]["where"] == {"ids": ["changed-doc"]}
    assert everything[0]["where"] == {"connector_id": "connector-1"}
