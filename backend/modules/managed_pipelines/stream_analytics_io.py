"""Input asset hydration and output datatable materialization for stream analytics."""

from __future__ import annotations

import hashlib
import uuid
from typing import Any

import pandas as pd
from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.graph.execution as _execution_graph
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.storage.tiered_read import TieredReadError, read_rows
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.stream_analytics_helpers import _columns_for_rows
from backend.modules.managed_pipelines.stream_analytics_types import (
    _OUTPUT_COLUMNS,
    _STATIC_INPUT_KEY,
    StreamAnalyticsResult,
)


def _stream_input_assets(
    session: Session,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> list[dict[str, Any]]:
    inputs: list[dict[str, Any]] = []
    for raw in definition_node.config.get("static_input_assets") or []:
        if not isinstance(raw, dict):
            continue
        asset = {"upstream_node_key": _STATIC_INPUT_KEY, **raw}
        inputs.append(_hydrate_asset_rows(session, project, asset))
    for dep in definition_node.dependencies or []:
        dep_key = str(dep.get("node_key") or "")
        upstream = run_nodes.get(dep_key)
        if upstream is None:
            continue
        for raw_asset in upstream.output_assets or []:
            if not isinstance(raw_asset, dict):
                continue
            asset = {"upstream_node_key": dep_key, **raw_asset}
            inputs.append(_hydrate_asset_rows(session, project, asset))
    return inputs


def _hydrate_asset_rows(
    session: Session,
    project: Project,
    asset: dict[str, Any],
) -> dict[str, Any]:
    if asset.get("asset_kind") != AssetKind.DATATABLE.value:
        return asset
    rows = asset.get("rows")
    if isinstance(rows, list):
        return asset
    preview_rows = asset.get("preview_rows")
    if isinstance(preview_rows, list):
        preview_columns = asset.get("preview_columns")
        return {
            **asset,
            "columns": preview_columns if isinstance(preview_columns, list) else [],
            "rows": preview_rows,
            "row_count": asset.get("row_count", len(preview_rows)),
            "rows_truncated": False,
            "read_source": "preview_rows",
        }
    asset_id = asset.get("asset_id")
    if not asset_id:
        return asset
    try:
        datatable_id = uuid.UUID(str(asset_id))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError("datatable input asset_id must be a UUID") from exc
    datatable = session.get(DataTable, datatable_id)
    if datatable is None or datatable.project_id != project.id:
        raise ManagedPipelineValidationError("datatable input is outside project scope")
    if datatable.tenant_id is not None and datatable.tenant_id != project.tenant_id:
        raise ManagedPipelineValidationError("datatable input is outside tenant scope")
    try:
        result = read_rows(session, datatable, limit=None)
    except TieredReadError as exc:
        raise ManagedPipelineValidationError("datatable input rows are unavailable") from exc
    return {
        **asset,
        "display_name": asset.get("display_name") or datatable.display_name,
        "columns": result.columns,
        "rows": result.rows,
        "row_count": datatable.row_count,
        "rows_truncated": False,
        "read_source": result.source,
    }


def _output_assets(
    session: Session,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    result: StreamAnalyticsResult,
) -> list[dict[str, Any]]:
    outputs = [
        _datatable_output(
            session,
            project,
            definition_node,
            "stream_normalized",
            "Stream normalized rows",
            result.normalized_rows,
        ),
        _datatable_output(
            session,
            project,
            definition_node,
            "stream_signals",
            "Stream analytics signals",
            result.signal_rows,
        ),
        _datatable_output(
            session,
            project,
            definition_node,
            "stream_anomalies",
            "Stream anomaly events",
            result.anomaly_rows,
        ),
        _datatable_output(
            session,
            project,
            definition_node,
            "stream_telemetry",
            "Stream analytics telemetry",
            result.telemetry_rows,
        ),
    ]
    if result.risk_feed_rows:
        outputs.append(
            _datatable_output(
                session,
                project,
                definition_node,
                "stream_risk_feed",
                "Stream risk feed",
                result.risk_feed_rows,
            )
        )
    if result.divergence_feed_rows:
        outputs.append(
            _datatable_output(
                session,
                project,
                definition_node,
                "stream_divergence_feed",
                "Stream divergence feed",
                result.divergence_feed_rows,
            )
        )
    if result.surveillance_rows:
        outputs.append(
            _datatable_output(
                session,
                project,
                definition_node,
                "stream_surveillance",
                "Stream surveillance checks",
                result.surveillance_rows,
            )
        )
    return [
        {
            **item,
            "analytics_node_key": run_node.node_key,
            "run_node_id": str(run_node.id),
            "processed_rows": result.processed_rows,
            "entity_count": result.entity_count,
        }
        for item in outputs
    ]


def _datatable_output(
    session: Session,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    role: str,
    display_name: str,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    columns = _columns_for_rows(rows) or _OUTPUT_COLUMNS.get(role, [])
    source_path = _output_source_path(definition_node, role)
    df = pd.DataFrame(rows, columns=columns or None)
    existing_table = _existing_output_table(session, project, source_path)
    table = create_table_from_dataframe(
        session,
        project.id,
        display_name,
        df,
        source_filename=f"{definition_node.node_key}-{role}.json",
        source_path=source_path,
        physical_name_hint=_output_physical_name_hint(
            display_name=display_name,
            source_path=source_path,
        ),
        target_datatable_id=existing_table.id if existing_table is not None else None,
        materialization_context={
            "pipeline_definition_id": definition_node.definition_id,
            "pipeline_definition_node_id": definition_node.node_id,
            "pipeline_node_key": definition_node.node_key,
            "pipeline_node_type": definition_node.node_type,
            "role": role,
        },
    )
    return {
        "asset_kind": AssetKind.DATATABLE.value,
        "asset_id": str(table.id),
        "role": role,
        "display_name": table.display_name,
        "row_count": table.row_count,
        "materialized": True,
        "preview_columns": columns,
        "preview_truncated": False,
    }


def _output_source_path(
    definition_node: _execution_graph.ExecutionNode,
    role: str,
) -> str:
    if definition_node.node_id:
        return f"managed_pipeline/node/{definition_node.node_id}/{role}"
    if definition_node.definition_id:
        return (
            f"managed_pipeline/definition/{definition_node.definition_id}/"
            f"{definition_node.node_key}/{role}"
        )
    return f"managed_pipeline/{definition_node.node_key}/{role}"


def _output_physical_name_hint(*, display_name: str, source_path: str) -> str:
    digest = hashlib.sha256(source_path.encode("utf-8")).hexdigest()[:12]
    return f"{display_name} {digest}"


def _existing_output_table(
    session: Session,
    project: Project,
    source_path: str,
) -> DataTable | None:
    return session.exec(
        select(DataTable)
        .where(DataTable.project_id == project.id)
        .where(DataTable.source_path == source_path)
        .where(col(DataTable.archived_at).is_(None))
        .order_by(col(DataTable.updated_at).desc())
    ).first()
