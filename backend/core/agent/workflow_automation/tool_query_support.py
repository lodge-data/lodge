"""Response-shaping helpers for QueryWorkflowAutomationTool."""

from __future__ import annotations

from typing import Any

from sqlmodel import col, select

from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode


def _operator_guidance(
    definition: ManagedPipelineDefinition,
    nodes: list[Any],
) -> dict[str, Any]:
    """Report setup an operator still owes this automation.

    Nothing here gates a run. An automation runs as soon as it exists; a node
    missing its delivery settings is a thing to finish, not a review gate.
    """
    configuration_nodes = [
        node
        for node in nodes
        if isinstance(node.config, dict) and node.config.get("configuration_required") is True
    ]
    setup_requirements = (
        [
            f"{len(configuration_nodes)} delivery node"
            f"{'' if len(configuration_nodes) == 1 else 's'} waiting for settings"
        ]
        if configuration_nodes
        else []
    )
    return {
        "triggers_enabled": definition.triggers_enabled,
        "setup_requirements": setup_requirements,
        "do_not_report_as_blocked": True,
        "operator_message": (
            "Pipeline exists and can run now; the listed setup is still unfinished."
            if setup_requirements
            else "Pipeline is ready."
        ),
    }


def serialize_run_node(node: ManagedPipelineRunNode) -> dict[str, Any]:
    """Serialize one run node, including why it failed or why it is waiting.

    ``errors`` and ``retry`` are the difference between a caller that can
    diagnose a run and one that can only watch it. Without them a node parked
    in connector transient-retry backoff reports RUNNING with an opaque phase
    string, which is indistinguishable from a hang -- so callers cancel a run
    that was retrying normally. ``error_samples`` entries are redacted at
    construction (``build_error_sample``), so they are safe to hand back.
    """
    counts = node.counts or {}
    serialized: dict[str, Any] = {
        "node_key": node.node_key,
        "status": node.status,
        "counts": counts,
        "outputs": [
            {
                "role": asset.get("role"),
                "asset_kind": asset.get("asset_kind"),
                "asset_id": asset.get("asset_id"),
                "display_name": asset.get("display_name"),
                "row_count": asset.get("row_count"),
                "materialized": asset.get("materialized"),
                "preview_truncated": asset.get("preview_truncated"),
            }
            for asset in (node.output_assets or [])
            if isinstance(asset, dict)
        ],
    }
    if node.error_samples:
        serialized["errors"] = [
            _serialize_error_sample(sample)
            for sample in node.error_samples
            if isinstance(sample, dict)
        ]
    if node.skipped_reason:
        serialized["skipped_reason"] = node.skipped_reason
    retry = _retry_state(counts)
    if retry is not None:
        serialized["retry"] = retry
    return serialized


def _serialize_error_sample(sample: dict[str, Any]) -> dict[str, Any]:
    serialized = {
        "message": sample.get("message"),
        "kind": sample.get("kind"),
        "where": sample.get("where"),
    }
    if sample.get("row_index") is not None:
        serialized["row_index"] = sample["row_index"]
    if sample.get("traceback"):
        serialized["traceback"] = sample["traceback"]
    return serialized


def _retry_state(counts: dict[str, Any]) -> dict[str, Any] | None:
    """Summarize an in-flight connector retry so a caller can wait deliberately."""
    attempt = counts.get("transient_retry_attempts")
    if attempt is None:
        return None
    max_attempts = counts.get("transient_retry_max_attempts")
    delay_seconds = counts.get("transient_retry_delay_seconds")
    summary: dict[str, Any] = {
        "attempt": attempt,
        "max_attempts": max_attempts,
        "delay_seconds": delay_seconds,
        "last_error": counts.get("last_transient_error"),
        "error_kind": counts.get("error_kind"),
    }
    if isinstance(delay_seconds, (int, float)) and isinstance(attempt, int):
        summary["guidance"] = (
            f"Connector is retrying attempt {attempt}"
            f"{f' of {max_attempts}' if max_attempts is not None else ''} after a "
            f"transient error, next attempt in about {int(delay_seconds)}s. This "
            "is backoff, not a hang: wait for it rather than cancelling the run."
        )
    return summary


def _serialize_run_with_nodes(session, run: ManagedPipelineRun) -> dict[str, Any]:
    nodes = list(
        session.exec(
            select(ManagedPipelineRunNode)
            .where(ManagedPipelineRunNode.run_id == run.id)
            .order_by(col(ManagedPipelineRunNode.node_key))
        ).all()
    )
    return {
        "id": str(run.id),
        "status": run.status,
        "project_branch_id": str(run.project_branch_id) if run.project_branch_id else None,
        "terminal_error_summary": run.terminal_error_summary,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "nodes": [serialize_run_node(node) for node in nodes],
        # A scenario run's verdict decides the run's terminal status (see
        # runs/finalization.py), so without the report the agent can see that
        # assertions failed but never which ones.
        "test_report": (run.aggregate_counts or {}).get("test_report"),
    }
