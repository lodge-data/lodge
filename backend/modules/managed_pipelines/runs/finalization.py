"""Managed-pipeline run finalization contract."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlmodel import Session

import backend.modules.managed_pipelines.events.service as _events
import backend.modules.managed_pipelines.ontology.border as _ontology_border
import backend.modules.managed_pipelines.runs.access_wait as _access_wait
import backend.modules.managed_pipelines.runs.state as _run_state
import backend.modules.managed_pipelines.runs.step_lineage as _step_lineage
from backend.models.assets.edges import EmitterEnvelope
from backend.models.pipelines.enums import ManagedPipelineRunEventKind, ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.edges import record_edge
from backend.modules.managed_pipelines.errors import ManagedPipelineAccessRefreshing
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runs.streaming import stream_position
from backend.modules.managed_pipelines.runs.webhook_claims import release_run_events
from backend.modules.managed_pipelines.service import run_nodes_for_run
from backend.modules.managed_pipelines.test_scenarios import (
    SCENARIO_FINGERPRINT_KEY,
    evaluate_test_scenario,
)
from backend.modules.managed_pipelines.typed_io.common import coerce_uuid


def finalize_run(
    session: Session,
    run: ManagedPipelineRun,
    definition_nodes: Mapping[str, ExecutionNode],
    *,
    now: datetime,
) -> None:
    from backend.core.jobs.cancel_flag import is_run_cancel_requested
    from backend.modules.managed_pipelines.ontology.readiness import (
        READINESS_ROLE,
        cancel_owned_requests,
    )

    cancelled = is_run_cancel_requested(run.id)
    test_run = bool((run.input_fingerprints or {}).get("test_run"))
    previous_status = run.status
    nodes = run_nodes_for_run(session, run.id)
    output_assets, aggregate_counts = _aggregate_node_results(nodes)
    # A live run's window position is run state, not a sum over its nodes.
    aggregate_counts.update(stream_position(run))
    if cancelled:
        output_assets = _ontology_border.retain_border_outputs(
            run.output_assets or [], output_assets
        )
    border_blockers: list[dict[str, Any]] = []
    border_dispatches: list[dict[str, Any]] = []
    if not cancelled and not test_run and _ready_for_border_ontology(aggregate_counts):
        try:
            with _access_wait.border_savepoint(session):
                border_blockers, not_set_up = _ontology_border.pipeline_border_ontology_review(
                    session,
                    run,
                    nodes,
                    definition_nodes,
                )
                if not_set_up:
                    for key, role in (
                        ("ontology_unmapped_tables", _ontology_border.UNMAPPED_TABLE_ROLE),
                        (
                            "ontology_unconfigured_documents",
                            _ontology_border.UNCONFIGURED_DOCUMENT_ROLE,
                        ),
                    ):
                        count = sum(1 for item in not_set_up if item["role"] == role)
                        if count:
                            aggregate_counts[key] = count
                    output_assets.extend(not_set_up)
                if border_blockers:
                    aggregate_counts["ontology_contract_blockers"] = len(border_blockers)
                    output_assets.extend(_ontology_contract_assets(border_blockers))
                else:
                    border_dispatches = _ontology_border.pipeline_border_ontology_dispatches(
                        session,
                        run,
                        nodes,
                        definition_nodes,
                        now=now,
                        previous_assets=run.output_assets or [],
                    )
                    if border_dispatches:
                        aggregate_counts["ontology_dispatches_queued"] = len(border_dispatches)
                        output_assets.extend(
                            _ontology_border.ontology_dispatch_assets(border_dispatches)
                        )
        except ManagedPipelineAccessRefreshing:
            _access_wait.hold_border_for_access(session, run, nodes, definition_nodes)
            border_blockers = []
            output_assets, aggregate_counts = _aggregate_node_results(nodes)
            aggregate_counts.update(stream_position(run))
            output_assets = _ontology_border.retain_border_outputs(
                run.output_assets or [], output_assets
            )

    readiness = [item for item in output_assets if item.get("role") == READINESS_ROLE]
    if cancelled:
        cancel_owned_requests(session, run=run, assets=readiness)
    pending = [
        item for item in readiness if item.get("status") not in {"completed", "failed", "cancelled"}
    ]
    failed = [item for item in readiness if item.get("status") in {"failed", "cancelled"}]
    aggregate_counts["ontology_pending"] = 0 if failed else len(pending)
    if failed:
        cancel_owned_requests(session, run=run, assets=readiness)
        aggregate_counts["ontology_failure"] = (
            failed[0].get("reason") or "Ontology materialization failed"
        )
    run.aggregate_counts = aggregate_counts
    run.output_assets = output_assets
    _set_terminal_status(
        run,
        nodes,
        aggregate_counts,
        border_blockers=border_blockers,
        now=now,
    )
    if cancelled:
        run.status = ManagedPipelineRunStatus.CANCELLED.value
        run.completed_at = now
        run.terminal_error_summary = "operator cancelled the pipeline run"
    scenario = (run.input_fingerprints or {}).get(SCENARIO_FINGERPRINT_KEY)
    scenario_evaluation_statuses = {
        *_run_state.TERMINAL_RUN_STATUSES,
        ManagedPipelineRunStatus.AWAITING_APPROVAL.value,
    }
    if not cancelled and isinstance(scenario, dict) and run.status in scenario_evaluation_statuses:
        report = evaluate_test_scenario(scenario, nodes)
        aggregate_counts["test_report"] = report
        if report["passed"]:
            run.status = ManagedPipelineRunStatus.SUCCEEDED.value
            run.completed_at = now
            run.terminal_error_summary = None
        else:
            run.status = ManagedPipelineRunStatus.FAILED.value
            run.completed_at = now
            run.terminal_error_summary = (
                f"{report['assertions_failed']} of {report['assertions_total']} "
                "business outcome assertions failed"
            )
    session.add(run)

    if run.status in _run_state.TERMINAL_RUN_STATUSES:
        release_run_events(session, run.id)
    if run.status in _run_state.TERMINAL_RUN_STATUSES and previous_status != run.status:
        kind = _run_terminal_event_kind(run.status)
        if kind:
            payload: dict[str, Any] = {
                "aggregate_counts": aggregate_counts,
                "output_assets": len(output_assets),
            }
            if run.terminal_error_summary:
                payload["terminal_error_summary"] = run.terminal_error_summary
            _events.emit_run_event(session, run, kind=kind, payload=payload, now=now)
        if not test_run and (
            run.status == ManagedPipelineRunStatus.SUCCEEDED.value or border_blockers
        ):
            _emit_workflow_output_lineage(session, run, nodes, definition_nodes, output_assets)


def _aggregate_node_results(
    nodes: list[ManagedPipelineRunNode],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    output_assets: list[dict[str, Any]] = []
    aggregate_counts: dict[str, Any] = {
        "nodes_total": len(nodes),
        "nodes_succeeded": 0,
        "nodes_failed": 0,
        "nodes_blocked": 0,
        "nodes_running": 0,
        "nodes_pending": 0,
        "nodes_skipped": 0,
        "nodes_cancelled": 0,
    }
    row_count = 0
    processed_files = 0
    for node in nodes:
        if node.status == ManagedPipelineRunStatus.SUCCEEDED.value:
            aggregate_counts["nodes_succeeded"] += 1
        elif node.status == ManagedPipelineRunStatus.FAILED.value:
            aggregate_counts["nodes_failed"] += 1
        elif node.status == ManagedPipelineRunStatus.BLOCKED.value:
            aggregate_counts["nodes_blocked"] = aggregate_counts.get("nodes_blocked", 0) + 1
        elif node.status == ManagedPipelineRunStatus.RUNNING.value:
            aggregate_counts["nodes_running"] += 1
        elif node.status == ManagedPipelineRunStatus.PENDING.value:
            aggregate_counts["nodes_pending"] += 1
        elif node.status == ManagedPipelineRunStatus.SKIPPED.value:
            aggregate_counts["nodes_skipped"] += 1
        elif node.status == ManagedPipelineRunStatus.CANCELLED.value:
            aggregate_counts["nodes_cancelled"] += 1
        for output_index, asset in enumerate(node.output_assets or []):
            if isinstance(asset, dict):
                output_assets.append(
                    {
                        **stamp_run_node_locator_fields(asset, node),
                        "output_index": output_index,
                    }
                )
        if isinstance(node.counts, dict):
            raw_rows = node.counts.get("row_count")
            if isinstance(raw_rows, int):
                row_count += raw_rows
            raw_processed = node.counts.get("processed_files")
            if isinstance(raw_processed, int):
                processed_files += raw_processed
    if row_count:
        aggregate_counts["row_count"] = row_count
    if processed_files:
        aggregate_counts["processed_files"] = processed_files
    return output_assets, aggregate_counts


def stamp_run_node_locator_fields(
    asset: dict[str, Any],
    run_node: ManagedPipelineRunNode,
) -> dict[str, Any]:
    """Stamp the run-node-derived fields that ``_workflow_output_locator`` keys
    the ``produces`` edge on, so every site that records workflow-output lineage
    for the same asset builds an identical locator.

    The incremental per-asset path (function_runtime) and the finalization
    backstop (``_aggregate_node_results``) both call this with the same run node.
    ``record_edge`` dedups on ``(upstream, downstream, edge_type, locator,
    downstream_locator)``, so identical locators make the finalization pass a
    true idempotent no-op over an already-recorded asset instead of emitting a
    second edge. Keep the stamped keys in sync with ``_workflow_output_locator``.
    """
    return {
        **asset,
        "node_key": run_node.node_key,
        "node_type": run_node.node_type,
        "run_node_id": str(run_node.id),
    }


def _emit_workflow_output_lineage(
    session: Session,
    run: ManagedPipelineRun,
    nodes: list[ManagedPipelineRunNode],
    definition_nodes: Mapping[str, ExecutionNode],
    output_assets: list[dict[str, Any]],
) -> None:
    """Record ``pipeline -runs-> step`` for each executed step, then
    ``pipeline -produces-> output`` only for outputs no step accounts for."""
    steps = _step_lineage.steps_for_run(session, run, nodes, definition_nodes)
    _step_lineage.record_runs_edges(session, run, steps)
    keyed = [(asset, _output_key(asset)) for asset in output_assets]
    accounted = _step_lineage.step_accounted_outputs(
        session, run, steps, [key for _, key in keyed if key is not None]
    )
    for asset, key in keyed:
        if key is None or key not in accounted:
            record_workflow_output_lineage_edge(session, run, asset)


def _output_key(asset: dict[str, Any]) -> _step_lineage.OutputKey | None:
    asset_kind = _step_lineage.asset_kind_of(asset.get("asset_kind"))
    asset_id = coerce_uuid(asset.get("asset_id"))
    if asset_kind is None or asset_id is None:
        return None
    return _step_lineage.output_key(asset.get("node_key"), (asset_kind, asset_id))


def record_workflow_output_lineage_edge(
    session: Session,
    run: ManagedPipelineRun,
    asset: dict[str, Any],
) -> None:
    """Record the ``produces`` lineage edge for one workflow output asset.

    Called both at run finalization and incrementally as each asset is
    materialized, so provenance is recorded at creation time and survives a
    later partial failure (a run that crashes mid-materialization still leaves
    every already-created asset with its lineage). ``record_edge`` is idempotent
    on the full locator tuple, so the finalization pass is a harmless backstop
    for anything an incremental call missed.
    """
    asset_kind = _step_lineage.asset_kind_of(asset.get("asset_kind"))
    asset_id = coerce_uuid(asset.get("asset_id"))
    if asset_kind is None or asset_id is None:
        return
    if not _step_lineage.asset_in_run_project(session, asset_kind, asset_id, run):
        return
    function_emitter = _function_emitter(asset, run)
    edge_metadata: dict[str, Any] = {
        "source": "workflow_automation_run",
        "managed_pipeline_run_id": str(run.id),
        "managed_pipeline_run_node_id": asset.get("run_node_id"),
        "node_key": asset.get("node_key"),
        "role": asset.get("role"),
        "function_id": asset.get("function_id"),
        "function_name": asset.get("function_name"),
        "trigger_reason": run.trigger_reason,
    }
    ai_provenance = asset.get("ai_provenance")
    if isinstance(ai_provenance, dict) and ai_provenance:
        edge_metadata["ai_provenance"] = {
            **ai_provenance,
            "action": "function_run",
            "function_id": str(asset.get("function_id") or ""),
            "function_name": str(asset.get("function_name") or ""),
        }
    record_edge(
        session,
        upstream_kind=AssetKind.WORKFLOW_AUTOMATION,
        upstream_id=run.definition_id,
        downstream_kind=asset_kind,
        downstream_id=asset_id,
        edge_type=_step_lineage.PRODUCES_EDGE_TYPE,
        edge_metadata=edge_metadata,
        created_by=run.actor_id,
        tenant_id=run.tenant_id,
        locator=_workflow_output_locator(asset, run),
        downstream_locator=_output_asset_locator(asset, asset_kind),
        emitter=function_emitter,
    )


def _function_emitter(asset: dict[str, Any], run: ManagedPipelineRun) -> EmitterEnvelope:
    raw = asset.get("function_emitter")
    node_key = str(asset.get("node_key") or "")
    if not isinstance(raw, dict) or not raw:
        return _step_lineage.pipeline_emitter(run, node_key)
    extra = _step_lineage.pipeline_emitter_extra(run, node_key)
    raw_extra = raw.get("extra")
    envelope_extra = raw_extra if isinstance(raw_extra, dict) else {}
    return EmitterEnvelope(
        emitter_kind=str(raw.get("kind") or "system"),
        user_id=coerce_uuid(raw.get("user_id")) or run.actor_id,
        model_id=str(raw["model_id"]) if raw.get("model_id") else None,
        conversation_id=coerce_uuid(raw.get("conversation_id")),
        tool_name=str(raw.get("tool_name") or "function"),
        turn_index=raw.get("turn_index") if isinstance(raw.get("turn_index"), int) else None,
        run_id=run.id,
        extra={**envelope_extra, **extra},
    )


def _workflow_output_locator(asset: dict[str, Any], run: ManagedPipelineRun) -> dict[str, Any]:
    locator: dict[str, Any] = {
        "surface": "output",
        "run_id": str(run.id),
    }
    for source_key, locator_key in (
        ("run_node_id", "run_node_id"),
        ("node_key", "node_key"),
        ("node_type", "node_type"),
        ("role", "output_role"),
        ("function_id", "function_id"),
        ("agent_task_id", "agent_task_id"),
    ):
        value = asset.get(source_key)
        if isinstance(value, uuid.UUID):
            locator[locator_key] = str(value)
        elif isinstance(value, str) and value:
            locator[locator_key] = value
    return locator


def _output_asset_locator(asset: dict[str, Any], asset_kind: AssetKind) -> dict[str, Any] | None:
    raw = asset.get("output_locator")
    if isinstance(raw, dict):
        return raw
    if asset_kind == AssetKind.DATATABLE:
        table_index = asset.get("table_index")
        if isinstance(table_index, int):
            return {"table_index": table_index}
    if asset_kind == AssetKind.DOCUMENT_WORKSPACE:
        workspace_path = asset.get("workspace_path")
        if isinstance(workspace_path, str) and workspace_path:
            return {"workspace_path": workspace_path}
    if asset_kind == AssetKind.FILE:
        filename = asset.get("filename")
        locator: dict[str, Any] = {"surface": "original_blob"}
        if isinstance(filename, str) and filename:
            locator["filename"] = filename
        return locator
    return None


def _ready_for_border_ontology(aggregate_counts: dict[str, Any]) -> bool:
    return (
        aggregate_counts["nodes_failed"] == 0
        and aggregate_counts.get("nodes_blocked", 0) == 0
        and aggregate_counts["nodes_cancelled"] == 0
        and aggregate_counts["nodes_running"] == 0
        and aggregate_counts["nodes_pending"] == 0
    )


def _ontology_contract_assets(blockers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "node_key": blocker["node_key"],
            "asset_kind": "ontology_contract",
            "asset_id": blocker["asset_id"],
            "role": "pipeline_border_ontology_contract",
            "source_asset_kind": blocker["asset_kind"],
            "ontology_projection_run_id": blocker["ontology_projection_run_id"],
            "contract_mode": blocker["contract_mode"],
            "contract_blockers": blocker["contract_blockers"],
            "contract_components": blocker["contract_components"],
        }
        for blocker in blockers
    ]


def _set_terminal_status(
    run: ManagedPipelineRun,
    nodes: list[ManagedPipelineRunNode],
    aggregate_counts: dict[str, Any],
    *,
    border_blockers: list[dict[str, Any]],
    now: datetime,
) -> None:
    if (
        aggregate_counts.get("ontology_pending")
        or aggregate_counts["nodes_running"]
        or aggregate_counts["nodes_pending"]
    ):
        run.status = ManagedPipelineRunStatus.RUNNING.value
        run.completed_at = None
        run.terminal_error_summary = None
    elif aggregate_counts.get("ontology_failure"):
        run.status = ManagedPipelineRunStatus.FAILED.value
        run.completed_at = now
        run.terminal_error_summary = aggregate_counts["ontology_failure"]
    elif aggregate_counts["nodes_failed"] > 0:
        run.status = ManagedPipelineRunStatus.FAILED.value
        run.completed_at = now
        failures = [
            node.error_samples[0]["message"]
            for node in nodes
            if node.status == ManagedPipelineRunStatus.FAILED.value and node.error_samples
        ]
        run.terminal_error_summary = failures[0] if failures else "one or more nodes failed"
    elif aggregate_counts.get("nodes_blocked", 0) > 0:
        run.status = ManagedPipelineRunStatus.BLOCKED.value
        run.completed_at = now
        blockers = [
            node.error_samples[0]["message"]
            for node in nodes
            if node.status == ManagedPipelineRunStatus.BLOCKED.value and node.error_samples
        ]
        run.terminal_error_summary = blockers[0] if blockers else "one or more nodes blocked"
    elif border_blockers:
        run.status = ManagedPipelineRunStatus.BLOCKED.value
        run.completed_at = now
        first = border_blockers[0]
        reasons = first.get("contract_blockers") or []
        run.terminal_error_summary = str(reasons[0]) if reasons else "Ontology contract incomplete"
    elif aggregate_counts["nodes_cancelled"] > 0:
        run.status = ManagedPipelineRunStatus.CANCELLED.value
        run.completed_at = now
        run.terminal_error_summary = "one or more nodes were cancelled"
    else:
        run.status = ManagedPipelineRunStatus.SUCCEEDED.value
        run.completed_at = now
        run.terminal_error_summary = None


def _run_terminal_event_kind(status: str) -> str | None:
    return {
        ManagedPipelineRunStatus.SUCCEEDED.value: ManagedPipelineRunEventKind.RUN_SUCCEEDED.value,
        ManagedPipelineRunStatus.FAILED.value: ManagedPipelineRunEventKind.RUN_FAILED.value,
        ManagedPipelineRunStatus.BLOCKED.value: ManagedPipelineRunEventKind.RUN_BLOCKED.value,
        ManagedPipelineRunStatus.CANCELLED.value: ManagedPipelineRunEventKind.RUN_CANCELLED.value,
    }.get(status)
