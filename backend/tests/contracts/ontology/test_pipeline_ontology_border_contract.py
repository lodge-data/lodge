from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.models.pipelines import ManagedPipelineRunNode, ManagedPipelineRunStatus
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.ontology.border import terminal_source_asset_refs

pytestmark = pytest.mark.unit


def _execution_node(
    node_key: str,
    *,
    node_type: str = "transform_run",
    config: dict[str, object] | None = None,
    dependencies: list[dict[str, object]] | None = None,
    enabled: bool = True,
) -> ExecutionNode:
    return ExecutionNode(
        node_key=node_key,
        node_type=node_type,
        config=config or {},
        dependencies=dependencies or [],
        enabled=enabled,
    )


def _run_node(
    node_key: str,
    *,
    status: str = ManagedPipelineRunStatus.SUCCEEDED.value,
    output_assets: list[Any] | None = None,
) -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        tenant_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        node_key=node_key,
        node_type="transform_run",
        status=status,
        output_assets=output_assets or [],
    )


def test_terminal_source_asset_refs_uses_definition_terminal_nodes_only() -> None:
    source_asset_id = uuid.uuid4()
    terminal_asset_id = uuid.uuid4()
    failed_asset_id = uuid.uuid4()
    definition_nodes = {
        "extract": _execution_node("extract"),
        "publish": _execution_node("publish", dependencies=[{"node_key": "extract"}]),
        "failed_publish": _execution_node(
            "failed_publish",
            dependencies=[{"node_key": "extract"}],
        ),
    }

    refs = terminal_source_asset_refs(
        [
            _run_node(
                "extract",
                output_assets=[
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(source_asset_id),
                    }
                ],
            ),
            _run_node(
                "publish",
                output_assets=[
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(terminal_asset_id),
                    }
                ],
            ),
            _run_node(
                "failed_publish",
                status=ManagedPipelineRunStatus.FAILED.value,
                output_assets=[
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(failed_asset_id),
                    }
                ],
            ),
        ],
        definition_nodes,
    )

    assert refs == [(AssetKind.DATATABLE, terminal_asset_id, "publish")]


def test_terminal_source_asset_refs_dedupes_supported_terminal_asset_refs() -> None:
    datatable_id = uuid.uuid4()
    document_id = uuid.uuid4()
    ignored_entity_id = uuid.uuid4()
    ignored_transform_id = uuid.uuid4()

    refs = terminal_source_asset_refs(
        [
            _run_node(
                "terminal",
                output_assets=[
                    {"asset_kind": AssetKind.DATATABLE.value, "asset_id": str(datatable_id)},
                    {"asset_kind": AssetKind.DATATABLE.value, "asset_id": str(datatable_id)},
                    {"asset_kind": AssetKind.DOCUMENT.value, "asset_id": str(document_id)},
                    {"asset_kind": AssetKind.DOCUMENT.value, "asset_id": str(document_id)},
                    {"asset_kind": AssetKind.ENTITY.value, "asset_id": str(ignored_entity_id)},
                    {
                        "asset_kind": AssetKind.TRANSFORM.value,
                        "asset_id": str(ignored_transform_id),
                    },
                ],
            )
        ],
        {"terminal": _execution_node("terminal")},
    )

    assert refs == [
        (AssetKind.DATATABLE, datatable_id, "terminal"),
        (AssetKind.DOCUMENT, document_id, "terminal"),
    ]


def test_reference_datatable_materialization_does_not_force_ontology_border() -> None:
    datatable_id = uuid.uuid4()

    refs = terminal_source_asset_refs(
        [
            _run_node(
                "publish_table",
                output_assets=[
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(datatable_id),
                        "role": "datatable_materialization",
                    }
                ],
            )
        ],
        {
            "publish_table": ExecutionNode(
                node_key="publish_table",
                node_type="datatable_materialization",
                config={"mode": "reference"},
                dependencies=[],
                enabled=True,
            )
        },
    )

    assert refs == []


def test_ontology_datatable_materialization_opts_into_ontology_border() -> None:
    datatable_id = uuid.uuid4()

    refs = terminal_source_asset_refs(
        [
            _run_node(
                "publish_entities",
                output_assets=[
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(datatable_id),
                        "role": "datatable_materialization",
                    }
                ],
            )
        ],
        {
            "publish_entities": ExecutionNode(
                node_key="publish_entities",
                node_type="datatable_materialization",
                config={"mode": "ontology_projection"},
                dependencies=[],
                enabled=True,
            )
        },
    )

    assert refs == [(AssetKind.DATATABLE, datatable_id, "publish_entities")]


def test_stream_analytics_outputs_do_not_force_ontology_border_by_default() -> None:
    datatable_id = uuid.uuid4()

    refs = terminal_source_asset_refs(
        [
            _run_node(
                "stream_signals",
                output_assets=[
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(datatable_id),
                        "role": "stream_signals",
                    }
                ],
            )
        ],
        {
            "stream_signals": ExecutionNode(
                node_key="stream_signals",
                node_type="stream_analytics",
                config={},
                dependencies=[],
                enabled=True,
            )
        },
    )

    assert refs == []


def test_stream_analytics_can_opt_into_ontology_border() -> None:
    datatable_id = uuid.uuid4()

    refs = terminal_source_asset_refs(
        [
            _run_node(
                "stream_signals",
                output_assets=[
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(datatable_id),
                        "role": "stream_signals",
                    }
                ],
            )
        ],
        {
            "stream_signals": ExecutionNode(
                node_key="stream_signals",
                node_type="stream_analytics",
                config={"requires_ontology_projection": True},
                dependencies=[],
                enabled=True,
            )
        },
    )

    assert refs == [(AssetKind.DATATABLE, datatable_id, "stream_signals")]


def test_lodge_project_operations_connector_outputs_do_not_force_ontology_border() -> None:
    datatable_id = uuid.uuid4()

    refs = terminal_source_asset_refs(
        [
            _run_node(
                "project_operations_monitor",
                output_assets=[
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(datatable_id),
                        "role": "connector_output",
                    }
                ],
            )
        ],
        {
            "project_operations_monitor": _execution_node(
                "project_operations_monitor",
                node_type="connector_sync",
                config={"connector_type": "lodge_project_operations"},
            )
        },
    )

    assert refs == []


def test_other_connector_outputs_still_force_ontology_border() -> None:
    datatable_id = uuid.uuid4()

    refs = terminal_source_asset_refs(
        [
            _run_node(
                "market_feed",
                output_assets=[
                    {
                        "asset_kind": AssetKind.DATATABLE.value,
                        "asset_id": str(datatable_id),
                        "role": "connector_output",
                    }
                ],
            )
        ],
        {
            "market_feed": _execution_node(
                "market_feed",
                node_type="connector_sync",
                config={"connector_type": "coinbase_market_data"},
            )
        },
    )

    assert refs == [(AssetKind.DATATABLE, datatable_id, "market_feed")]


def test_terminal_source_asset_refs_ignores_unknown_and_malformed_assets() -> None:
    refs = terminal_source_asset_refs(
        [
            _run_node(
                "terminal",
                output_assets=[
                    {"asset_kind": "unknown", "asset_id": str(uuid.uuid4())},
                    {"asset_kind": AssetKind.DATATABLE.value, "asset_id": "not-a-uuid"},
                    "not-an-object",
                ],
            )
        ],
        {"terminal": _execution_node("terminal")},
    )

    assert refs == []
