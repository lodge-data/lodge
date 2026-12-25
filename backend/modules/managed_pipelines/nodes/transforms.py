"""Transform-derived managed-pipeline node definitions."""

from __future__ import annotations

from typing import Any

from backend.models.pipelines import ManagedPipelineNodeType
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.nodes.constants import (
    COMMON_UPSTREAM_OPTIONAL,
    NODE_PROGRESS_EVENT,
    PRIMITIVE_ASSET_BUNDLE,
)
from backend.modules.managed_pipelines.nodes.types import (
    PipelineNodeDefinition,
    PipelineNodePort,
)
from backend.modules.transforms.operation_registry import OPERATION_KIND_CODE


def transform_node_definition(
    *,
    transform_kind: str,
    operation_kind: str,
    label: str,
    description: str,
    managed_execution: bool,
    config_schema: dict[str, Any],
) -> PipelineNodeDefinition:
    return PipelineNodeDefinition(
        key=f"transform:{transform_kind}",
        node_type=ManagedPipelineNodeType.TRANSFORM_RUN.value,
        category="transform",
        label=label,
        description=description,
        icon=_transform_node_icon(transform_kind, operation_kind),
        color="fuchsia",
        draft_config_schema=config_schema,
        executable_required_config=frozenset({"transform_id"}),
        optional_config=frozenset(
            {
                "operation_kind",
                "transform_kind",
                "published_only",
                "downstream_policy",
                "operation_config_overrides",
            }
        )
        | COMMON_UPSTREAM_OPTIONAL,
        default_config={
            "operation_kind": operation_kind,
            "transform_kind": transform_kind,
        },
        input_ports=(
            PipelineNodePort(
                key="inputs",
                label="Primitive inputs",
                asset_kind=PRIMITIVE_ASSET_BUNDLE,
                direction="input",
                cardinality="many",
                required=False,
            ),
            PipelineNodePort(
                key="tables",
                label="Input tables",
                asset_kind=AssetKind.DATATABLE.value,
                direction="input",
                cardinality="many",
                required=False,
            ),
            PipelineNodePort(
                key="documents",
                label="Input documents",
                asset_kind=AssetKind.DOCUMENT.value,
                direction="input",
                cardinality="many",
                required=False,
            ),
        ),
        output_ports=(
            PipelineNodePort(
                key="table",
                label="Output table",
                asset_kind=AssetKind.DATATABLE.value,
                direction="output",
            ),
        ),
        emitted_events=("datatable.materialized",),
        progress_events=(NODE_PROGRESS_EVENT,),
        materialized_asset_kinds=(AssetKind.DATATABLE.value,),
        runtime_handler="transform_run",
        concrete_type=f"{transform_kind}:{operation_kind}",
    )


def _transform_node_icon(transform_kind: str, operation_kind: str) -> str:
    if operation_kind == OPERATION_KIND_CODE:
        if transform_kind == "sql":
            return "sql"
        if transform_kind == "python":
            return "python"
        return "transform"
    return operation_kind


__all__ = ["transform_node_definition"]
