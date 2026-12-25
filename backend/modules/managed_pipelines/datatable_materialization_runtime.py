"""Runtime for managed-pipeline DataTable materialization nodes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import Session

import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.state as _run_state
import backend.modules.managed_pipelines.runtime.inputs as _runtime_inputs
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.lineage.materialization_contract import build_materialization_event_payload
from backend.modules.lineage.service.materializations import record_materialization
from backend.modules.managed_pipelines.node_roles import DATATABLE_MATERIALIZATION_ROLE
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.test_scenarios import (
    sum_output_asset_row_counts,
)


def dispatch_datatable_materialization_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    if (
        not definition_node.config.get("datatable_id")
        and str(definition_node.config.get("mode") or "materialize_upstream")
        == "materialize_upstream"
    ):
        upstream_assets = _upstream_datatable_assets(definition_node, run_nodes)
        if upstream_assets:
            _run_state.mark_node_running(run_node, now)
            _run_state.mark_node_succeeded(
                run_node,
                now=datetime.now(timezone.utc),
                counts={
                    "phase": "complete",
                    "materialized_tables": len(upstream_assets),
                    "row_count": sum_output_asset_row_counts(upstream_assets),
                },
                output_assets=[
                    {
                        **asset,
                        "role": DATATABLE_MATERIALIZATION_ROLE,
                    }
                    for asset in upstream_assets
                ],
            )
            session.add(run_node)
            session.flush()
            return

    datatable_id = _target_datatable_id(definition_node, run_nodes)
    datatable = session.get(DataTable, datatable_id)
    if (
        datatable is None
        or datatable.project_id != project.id
        or datatable.tenant_id != project.tenant_id
        or datatable.archived_at is not None
    ):
        raise ManagedPipelineValidationError("datatable_id references a missing DataTable")

    _run_state.mark_node_running(run_node, now)
    run_node.counts = {"phase": "materializing", "phase_label": "Materializing DataTable"}
    session.add(run_node)
    session.flush()

    context = _runtime_inputs.managed_pipeline_materialization_context(
        project=project,
        definition_node=definition_node,
        run_node=run_node,
        actor_id=actor_id,
    )
    materialization_metadata = build_materialization_event_payload(
        base={
            "source": "managed_pipeline.datatable_materialization",
            "row_count": datatable.row_count,
            "mode": str(definition_node.config.get("mode") or "reference"),
        },
        producer_kind="managed_pipeline",
        producer_id=run_node.run_id,
        materialization_role="managed_pipeline_output",
        target_asset_kind=AssetKind.DATATABLE,
        target_asset_id=datatable.id,
        target_mode="reference_existing",
        materialization_context=context,
    )
    materialization = record_materialization(
        session,
        asset_kind=AssetKind.DATATABLE,
        asset_id=datatable.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        metadata=materialization_metadata,
    )
    _publish_datatable_materialized_event(
        session,
        project=project,
        datatable=datatable,
        run_node=run_node,
        actor_id=actor_id,
        materialization_id=materialization.id,
        context=context,
    )

    _run_state.mark_node_succeeded(
        run_node,
        now=datetime.now(timezone.utc),
        counts={
            "phase": "complete",
            "row_count": datatable.row_count,
            "materialization_id": str(materialization.id),
        },
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(datatable.id),
                "role": DATATABLE_MATERIALIZATION_ROLE,
                "display_name": datatable.display_name,
                "row_count": datatable.row_count,
                "materialization_id": str(materialization.id),
            }
        ],
    )
    if str(definition_node.config.get("mode") or "reference") in {
        "ontology",
        "ontology_projection",
    }:
        from backend.modules.managed_pipelines.ontology.readiness_nodes import start_node_readiness

        start_node_readiness(session, run_node, datatable, now)
    session.add(run_node)
    session.flush()


def _target_datatable_id(
    definition_node: _execution_graph.ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> uuid.UUID:
    configured = definition_node.config.get("datatable_id")
    if configured:
        return _coerce_uuid(configured, "datatable_id")
    upstream_key = str(definition_node.config.get("upstream_node_key") or "").strip()
    if not upstream_key:
        upstreams = [str(dep.get("node_key")) for dep in definition_node.dependencies or []]
        upstream_key = upstreams[0] if upstreams else ""
    if not upstream_key:
        raise ManagedPipelineValidationError(
            "datatable_materialization requires datatable_id or upstream_node_key"
        )
    upstream = run_nodes.get(upstream_key)
    if upstream is None:
        raise ManagedPipelineValidationError(
            "datatable_materialization upstream node was not found"
        )
    for asset in upstream.output_assets or []:
        if isinstance(asset, dict) and asset.get("asset_kind") == AssetKind.DATATABLE.value:
            return _coerce_uuid(asset.get("asset_id"), "asset_id")
    raise ManagedPipelineValidationError(
        "datatable_materialization upstream node did not produce a DataTable"
    )


def _upstream_datatable_assets(
    definition_node: _execution_graph.ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> list[dict[str, Any]]:
    upstream_key = str(definition_node.config.get("upstream_node_key") or "").strip()
    if not upstream_key:
        upstreams = [str(dep.get("node_key")) for dep in definition_node.dependencies or []]
        upstream_key = upstreams[0] if upstreams else ""
    if not upstream_key:
        raise ManagedPipelineValidationError(
            "datatable_materialization requires datatable_id or upstream_node_key"
        )
    upstream = run_nodes.get(upstream_key)
    if upstream is None:
        raise ManagedPipelineValidationError(
            "datatable_materialization upstream node was not found"
        )
    return [
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(asset["asset_id"]),
            "display_name": str(asset.get("display_name") or "DataTable"),
            "row_count": int(asset.get("row_count") or 0),
            **(
                {"preview_columns": asset["preview_columns"]}
                if isinstance(asset.get("preview_columns"), list)
                else {}
            ),
            **(
                {"preview_rows": asset["preview_rows"]}
                if isinstance(asset.get("preview_rows"), list)
                else {}
            ),
            **({"rows": asset["rows"]} if isinstance(asset.get("rows"), list) else {}),
            "preview_truncated": False,
        }
        for asset in upstream.output_assets or []
        if (
            isinstance(asset, dict)
            and asset.get("asset_kind") == AssetKind.DATATABLE.value
            and asset.get("asset_id")
        )
    ]


def _publish_datatable_materialized_event(
    session: Session,
    *,
    project: Project,
    datatable: DataTable,
    run_node: ManagedPipelineRunNode,
    actor_id: Optional[uuid.UUID],
    materialization_id: uuid.UUID,
    context: dict[str, Any],
) -> None:
    payload = build_materialization_event_payload(
        base={
            "source": "managed_pipeline.datatable_materialization",
            "row_count": datatable.row_count,
        },
        producer_kind="managed_pipeline",
        producer_id=run_node.run_id,
        materialization_role="managed_pipeline_output",
        target_asset_kind=AssetKind.DATATABLE,
        target_asset_id=datatable.id,
        target_mode="reference_existing",
        materialization_id=materialization_id,
        materialization_context=context,
    )
    publish_and_persist(
        session,
        build_domain_event(
            actor_id=actor_id,
            verb="datatable.materialized",
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=datatable.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            payload=payload,
        ),
    )


def _coerce_uuid(value: Any, field_name: str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError(f"{field_name} must be a UUID") from exc


__all__ = ["dispatch_datatable_materialization_node"]
