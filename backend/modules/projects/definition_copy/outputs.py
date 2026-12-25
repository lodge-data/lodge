"""Bind pipeline-written tables to the step and output that write them.

A template table a function step writes is copied empty; its copy must be
bound to the copied step, or the step's first run would create a new table
and the copied mapping would never see its rows.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.function_materialize import (
    PIPELINE_FUNCTION_PRODUCER_KIND,
)
from backend.modules.projects.definition_copy.errors import DefinitionCopyError
from backend.modules.projects.definition_copy.ids import IdMap
from backend.modules.projects.definition_copy.template import Template


def bind_function_outputs(session: Session, template: Template, *, freeze_unbound: bool) -> None:
    """Resolve each pipeline-written table to the pipeline step and output that writes it.

    A table whose writing step is no longer in the template refuses the copy,
    or with ``freeze_unbound`` (a copy that keeps the template's data) is
    copied as a frozen table holding the rows that step last wrote.
    """
    pipelines = {asset.source_id: asset for asset in template.pipelines}
    for table in template.tables:
        producer_ref = table.payload.pop("_producer_ref")
        if table.payload["producer_kind"] != PIPELINE_FUNCTION_PRODUCER_KIND:
            continue
        definition_text, _, node_key = str(producer_ref or "").partition(":")
        try:
            definition_id = uuid.UUID(definition_text)
        except ValueError:
            definition_id = None
        pipeline = pipelines.get(definition_id) if definition_id is not None else None
        if pipeline is None or node_key not in {
            node["node_key"] for node in pipeline.payload["nodes"]
        }:
            if freeze_unbound:
                table.payload["producer_kind"] = None
                table.payload["frozen_from"] = {"kind": "retired_pipeline_step"}
                continue
            raise DefinitionCopyError(
                f"Table {table.label!r} was written by a pipeline step that is not part of "
                "the template, so the copy cannot bind it."
            )
        recorded = session.exec(
            select(ManagedPipelineRunNode.output_assets)
            .where(ManagedPipelineRunNode.definition_id == definition_id)
            .where(ManagedPipelineRunNode.node_key == node_key)
            .where(
                col(ManagedPipelineRunNode.output_assets).contains(
                    [{"asset_kind": AssetKind.DATATABLE.value, "asset_id": str(table.source_id)}]
                )
            )
            .order_by(
                col(ManagedPipelineRunNode.completed_at).desc().nulls_last(),
                col(ManagedPipelineRunNode.created_at).desc(),
            )
            .limit(1)
        ).first()
        output = next(
            (
                asset
                for asset in recorded or []
                if isinstance(asset, dict) and asset.get("asset_id") == str(table.source_id)
            ),
            None,
        )
        if output is None:
            raise DefinitionCopyError(
                f"Table {table.label!r} has no recorded pipeline output naming it, so the "
                "copy cannot bind it to its pipeline step. Run the template pipeline once."
            )
        binding = {
            "asset_kind": AssetKind.DATATABLE.value,
            "display_name": str(output.get("display_name") or table.label),
        }
        if output.get("role") is not None:
            binding["role"] = output["role"]
        table.payload["producer"] = {
            "definition_id": str(definition_id),
            "node_key": node_key,
            "output": binding,
        }


def output_bindings(
    template: Template, ids: IdMap
) -> dict[uuid.UUID, dict[str, list[dict[str, Any]]]]:
    """Copied definition id -> node key -> the copied tables that step writes."""
    bindings: dict[uuid.UUID, dict[str, list[dict[str, Any]]]] = {}
    for table in template.tables:
        producer = table.payload["producer"]
        if producer is None:
            continue
        definition_id = ids.created[uuid.UUID(producer["definition_id"])]
        output = {**producer["output"], "asset_id": str(ids.created[table.source_id])}
        bindings.setdefault(definition_id, {}).setdefault(producer["node_key"], []).append(output)
    return bindings
