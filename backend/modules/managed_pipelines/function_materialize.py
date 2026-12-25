"""Materialization of inline function outputs into Lodge assets."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pandas as pd
from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.graph.execution as _execution_graph
from backend.core.files import create_file_asset
from backend.core.tables.ingestion.branching import visible_table_or_none
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.automation import Function
from backend.models.base import utcnow
from backend.models.file_asset import FUNCTION_OUTPUT_FILE_SOURCE
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.function_geo_overlay import (
    admit_output_overlay,
    publish_output_overlay,
)
from backend.modules.managed_pipelines.function_manifest import (
    _decode_inline_file_output,
    _inline_output_columns,
    _preview_columns,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError


def _function_output_lineage_asset(
    materialized_asset: dict[str, Any],
    function: Function,
    run_node: ManagedPipelineRunNode,
) -> dict[str, Any]:
    """Build the asset descriptor used to record the ``produces`` lineage edge
    for one materialized function output.

    The run-node locator fields are stamped through finalization's
    ``stamp_run_node_locator_fields`` -- the same helper finalization's backstop
    uses -- so the incrementally-recorded edge and the finalization edge build an
    identical locator and ``record_edge`` dedups them to a single edge. Function
    provenance (id/name/emitter/ai_provenance) is layered on for the edge
    metadata. Module-level (not a closure) so the descriptor is unit-testable.
    """
    from backend.modules.managed_pipelines.runs.finalization import (
        stamp_run_node_locator_fields,
    )

    return stamp_run_node_locator_fields(
        {
            **materialized_asset,
            "function_id": str(function.id),
            "function_name": function.name,
            "function_emitter": dict(function.provenance_emitter or {}),
            "ai_provenance": dict(function.ai_provenance or {}),
        },
        run_node,
    )


def _materialize_inline_outputs(
    session: Session,
    project: Project,
    function: Function,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    manifest: dict[str, Any],
) -> dict[str, Any]:
    outputs = manifest.get("outputs")
    if not isinstance(outputs, list):
        return manifest
    materialized_outputs: list[Any] = []
    changed = False
    # Two outputs of one run must never resolve to the same prior table.
    claimed_table_ids: set[uuid.UUID] = set()

    # Record provenance as each asset is created, not only at run finalization.
    # A large fan-out (one document per page) can fail partway; recording +
    # committing the produces-lineage edge per asset means every already-created
    # asset keeps its lineage even if a later asset in the same run fails.
    from backend.modules.managed_pipelines.runs.finalization import (
        record_workflow_output_lineage_edge,
    )

    run = session.get(ManagedPipelineRun, run_node.run_id)

    def _record_output_lineage(materialized_asset: Any) -> Any:
        if (
            run is not None
            and isinstance(materialized_asset, dict)
            and materialized_asset.get("asset_id")
        ):
            record_workflow_output_lineage_edge(
                session,
                run,
                _function_output_lineage_asset(materialized_asset, function, run_node),
            )
            from backend.modules.managed_pipelines.runtime.artifact_access import (
                protect_produced_artifact,
            )

            protect_produced_artifact(
                session,
                project,
                run_node,
                materialized_asset,
                written=materialized_asset.get("asset_kind") == "datatable",
            )
            session.commit()
        return materialized_asset

    for index, output in enumerate(outputs):
        if not isinstance(output, dict):
            materialized_outputs.append(output)
            continue
        if output.get("asset_kind") == AssetKind.FILE.value and output.get("asset_id") is None:
            materialized_outputs.append(
                _record_output_lineage(
                    _materialize_file_output(
                        session,
                        project,
                        function,
                        definition_node,
                        run_node,
                        output,
                        index=index,
                    )
                )
            )
            changed = True
            continue
        if output.get("asset_kind") == AssetKind.DOCUMENT.value and output.get("asset_id") is None:
            materialized_outputs.append(
                _record_output_lineage(
                    _materialize_document_output(
                        project,
                        function,
                        definition_node,
                        run_node,
                        output,
                        index=index,
                    )
                )
            )
            changed = True
            continue
        if (
            output.get("asset_kind") != AssetKind.DATATABLE.value
            or output.get("asset_id") is not None
            or "rows" not in output
        ):
            materialized_outputs.append(output)
            continue
        rows = output.get("rows")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ManagedPipelineValidationError(f"outputs[{index}].rows must be objects")
        columns = _inline_output_columns(output.get("columns"), rows, index=index)
        preview_columns = columns or _preview_columns(None, rows)
        display_name = str(output.get("display_name") or function.name or "Function output")
        dataframe = pd.DataFrame(rows, columns=columns)
        # A re-run replaces the table this node produced last time, found by
        # the node's own output history. Any other table, including one that
        # shares the display name, is never a target; a first run creates a
        # new table under a physical name no other table holds.
        owned_dt_id = _owned_output_table_id(
            session,
            run_node,
            display_name=display_name[:256],
            role=output.get("role"),
            claimed=claimed_table_ids,
        )
        datatable = create_table_from_dataframe(
            session,
            project.id,
            display_name=display_name[:256],
            df=dataframe,
            source_filename=f"{run_node.node_key}.json",
            target_datatable_id=owned_dt_id,
            producer_kind=PIPELINE_FUNCTION_PRODUCER_KIND,
            producer_ref=_producer_ref(run_node),
            # Rows identical to the table's current ones keep its snapshot, so
            # a scheduled re-run does not retire the snapshot that models
            # downstream were trained on. The run is still an event that other
            # pipelines can be triggered by.
            skip_unchanged=True,
            emit_unchanged_materialization=True,
            before_publish=_stamp_written,
            materialization_context={
                "producer_kind": "managed_pipeline",
                "producer_id": str(run_node.run_id),
                "managed_pipeline_run_id": str(run_node.run_id),
                "managed_pipeline_run_node_id": str(run_node.id),
                "managed_pipeline_definition_id": str(run_node.definition_id),
                "managed_pipeline_node_key": run_node.node_key,
                "managed_pipeline_node_type": definition_node.node_type,
                "function_id": str(function.id),
                "function_name": function.name,
                "project_id": str(project.id),
            },
        )
        claimed_table_ids.add(datatable.id)
        materialized = {
            key: value
            for key, value in output.items()
            if key not in {"rows", "columns", "asset_id"}
        }
        materialized.update(
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(datatable.id),
                "display_name": datatable.display_name,
                "row_count": datatable.row_count,
                "preview_columns": preview_columns,
                "preview_rows": [
                    {key: row.get(key) for key in preview_columns}
                    for row in rows
                    if isinstance(row, dict)
                ],
                "preview_truncated": False,
            }
        )
        materialized_outputs.append(_record_output_lineage(materialized))
        changed = True
    if not changed:
        return manifest
    return {**manifest, "outputs": materialized_outputs}


def _stamp_written(_session: Session, table: DataTable) -> None:
    """Mark the table written by this step even when its rows were already current.

    The step's access evidence admits only a table written since the step
    started, and a kept snapshot changes no other column.
    """
    table.updated_at = utcnow()


#: ``DataTable.producer_kind`` of tables Lodge created from inline rows.
PIPELINE_FUNCTION_PRODUCER_KIND = "pipeline_function"
#: Prior runs searched for this output's table. A pass-through entry naming
#: someone else's table never qualifies, so older runs are consulted too.
_PRIOR_RUN_LIMIT = 20


def _producer_ref(run_node: ManagedPipelineRunNode) -> str:
    return f"{run_node.definition_id}:{run_node.node_key}"


def _owned_output_table_id(
    session: Session,
    run_node: ManagedPipelineRunNode,
    *,
    display_name: str,
    role: Any,
    claimed: set[uuid.UUID],
) -> uuid.UUID | None:
    """The live table this pipeline node last produced for this output, if any.

    Candidates come from the node's own recorded outputs (same definition,
    node key, display name and role). A candidate is owned only when Lodge
    created it from this node's inline rows, per the server-set producer
    stamp: a function that once passed an existing table through as an
    output (an upload, a connector or transform table) gains no write access
    to it.
    """

    output_match: dict[str, Any] = {
        "asset_kind": AssetKind.DATATABLE.value,
        "display_name": display_name,
    }
    if role is not None:
        output_match["role"] = role
    prior_outputs = session.scalars(
        select(ManagedPipelineRunNode.output_assets)
        .where(
            col(ManagedPipelineRunNode.project_id) == run_node.project_id,
            col(ManagedPipelineRunNode.definition_id) == run_node.definition_id,
            col(ManagedPipelineRunNode.node_key) == run_node.node_key,
            col(ManagedPipelineRunNode.id) != run_node.id,
            col(ManagedPipelineRunNode.output_assets).contains([output_match]),
        )
        .order_by(
            col(ManagedPipelineRunNode.completed_at).desc().nulls_last(),
            col(ManagedPipelineRunNode.created_at).desc(),
        )
        .limit(_PRIOR_RUN_LIMIT)
    ).all()
    producer_ref = _producer_ref(run_node)
    for assets in prior_outputs:
        for asset in assets or []:
            if not isinstance(asset, dict) or any(
                asset.get(key) != value for key, value in output_match.items()
            ):
                continue
            try:
                table_id = uuid.UUID(str(asset.get("asset_id")))
            except ValueError:
                continue
            table = visible_table_or_none(session, table_id)
            if (
                table is not None
                and table.project_id == run_node.project_id
                and table.archived_at is None
                and table.connector_config_id is None
                and table.producer_kind == PIPELINE_FUNCTION_PRODUCER_KIND
                and table.producer_ref == producer_ref
                and table.id not in claimed
                and table_id not in claimed
            ):
                return table_id
    return None


def _materialize_file_output(
    session: Session,
    project: Project,
    function: Function,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    output: dict[str, Any],
    *,
    index: int,
) -> dict[str, Any]:
    content, filename, content_type = _decode_inline_file_output(output, index=index)
    overlay = admit_output_overlay(output, index=index)
    display_name = str(output.get("display_name") or filename.rsplit(".", 1)[0] or function.name)
    text = output.get("text")
    materialized_text = text if isinstance(text, str) else ""
    file_asset = create_file_asset(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=function.created_by,
        data=content,
        filename=filename,
        content_type=content_type,
        name=display_name,
        preview_text=materialized_text,
        metadata={
            "source": FUNCTION_OUTPUT_FILE_SOURCE,
            "managed_pipeline_run_id": str(run_node.run_id),
            "managed_pipeline_run_node_id": str(run_node.id),
            "managed_pipeline_definition_id": str(run_node.definition_id),
            "managed_pipeline_node_key": run_node.node_key,
            "managed_pipeline_node_type": definition_node.node_type,
            "function_id": str(function.id),
            "function_name": function.name,
        },
    )
    if overlay is not None:
        publish_output_overlay(
            session,
            project=project,
            function=function,
            run_node=run_node,
            overlay=overlay,
            file_asset=file_asset,
            data=content,
            index=index,
        )
    materialized = {
        key: value
        for key, value in output.items()
        if key
        not in {
            "asset_id",
            "content_base64",
            "content",
            "metadata",
            "source_path",
            "text",
        }
    }
    materialized.update(
        {
            "asset_kind": AssetKind.FILE.value,
            "asset_id": str(file_asset.id),
            "display_name": file_asset.name,
            "filename": file_asset.filename,
            "content_type": file_asset.content_type,
            "size_bytes": file_asset.size_bytes,
            "preview_text": file_asset.preview_text,
        }
    )
    return materialized


def _materialize_document_output(
    project: Project,
    function: Function,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    output: dict[str, Any],
    *,
    index: int,
) -> dict[str, Any]:
    content, filename, content_type = _decode_inline_file_output(output, index=index)
    display_name = str(output.get("display_name") or filename.rsplit(".", 1)[0] or function.name)
    source_label = Path(str(output.get("source_path") or filename)).name.strip() or filename
    source_path = f"function:{run_node.definition_id}:{run_node.node_key}:{index}:{source_label}"
    output_metadata = output.get("metadata")
    if not isinstance(output_metadata, dict):
        output_metadata = {}
    metadata = {
        **output_metadata,
        "source": "function_document_output",
        "managed_pipeline_run_id": str(run_node.run_id),
        "managed_pipeline_run_node_id": str(run_node.id),
        "managed_pipeline_definition_id": str(run_node.definition_id),
        "managed_pipeline_node_key": run_node.node_key,
        "managed_pipeline_node_type": definition_node.node_type,
        "function_id": str(function.id),
        "function_name": function.name,
    }
    # Function outputs materialize in the dramatiq worker, where the global
    # ingestion pipeline is never set (the API sets it at startup). Use the
    # worker's builder, and run process_file on the SAME persistent event loop
    # the pipeline is bound to. ``asyncio.run`` would spin up a fresh loop per
    # call and the pipeline's cached async clients would raise "Future attached
    # to a different loop" -- which is why the connector path also runs on the
    # worker loop rather than ``asyncio.run``.
    from backend.workers.runtime import get_loop, get_pipeline, get_session

    pipeline = get_pipeline(get_session)
    try:
        result = get_loop().run_until_complete(
            pipeline.process_file(
                filename=source_path,
                data=content,
                mime_type=content_type,
                project_id=project.id,
                title=display_name,
                extra_metadata=metadata,
            )
        )
    except RuntimeError as exc:
        raise ManagedPipelineValidationError("document ingestion pipeline is unavailable") from exc
    if result.document_id is None or result.asset_kind != AssetKind.DOCUMENT.value:
        raise ManagedPipelineValidationError(
            f"outputs[{index}] could not be materialized as a document"
        )
    if result.status == "failed":
        raise ManagedPipelineValidationError(
            f"outputs[{index}] document ingestion failed: {result.error or 'unknown error'}"
        )
    materialized = {
        key: value
        for key, value in output.items()
        if key
        not in {
            "asset_id",
            "content_base64",
            "content",
            "metadata",
            "source_path",
            "text",
        }
    }
    materialized.update(
        {
            "asset_kind": AssetKind.DOCUMENT.value,
            "asset_id": str(result.document_id),
            "display_name": display_name,
            "filename": filename,
            "mime_type": content_type,
            "content_type": content_type,
            "chunk_count": result.chunk_count,
            "ingest_status": result.status,
        }
    )
    return materialized
