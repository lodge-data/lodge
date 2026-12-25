"""Hold a finished step while access catches up with the data it wrote.

A step's outputs are sealed with the evidence of who could read their sources.
Right after a write, each written table is held from other transactions until
the access worker classifies it.
Failing the step then throws away work that is already done (a 90 minute
connector sync, say), so the step is held instead: it keeps its outputs and
counts, the run stays open, and a later advance seals it once access is current.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from sqlmodel import Session

from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runs.state import defer_node
from backend.modules.permissions.data_access.record_holds import (
    datatable_ids,
    table_held,
)

ACCESS_WAIT_PHASE = "waiting_for_access"
_WAITING = {"phase": ACCESS_WAIT_PHASE, "phase_label": "Waiting for access to finish updating"}
_HELD_COUNTS = "held_counts"
_HELD_COMPLETED_AT = "held_completed_at"


def _is_held(node: ManagedPipelineRunNode) -> bool:
    return (
        node.status == ManagedPipelineRunStatus.RUNNING.value
        and (node.counts or {}).get("phase") == ACCESS_WAIT_PHASE
    )


def hold_for_access(run_node: ManagedPipelineRunNode) -> None:
    """Keep a succeeded step open until its outputs can be sealed."""
    if _is_held(run_node):
        return
    completed_at = run_node.completed_at
    run_node.status = ManagedPipelineRunStatus.RUNNING.value
    run_node.completed_at = None
    run_node.counts = {
        **_WAITING,
        _HELD_COUNTS: dict(run_node.counts or {}),
        _HELD_COMPLETED_AT: completed_at.isoformat() if completed_at else None,
    }


def defer_for_access(run_node: ManagedPipelineRunNode) -> None:
    """Put a step whose inputs are hidden back to pending; it never ran."""
    defer_node(run_node, dict(_WAITING))


def resume_access_waits(session: Session, run_nodes: dict[str, ManagedPipelineRunNode]) -> None:
    """Return held steps to succeeded once their tables are readable again.

    A step whose tables are still hidden stays held without a seal attempt, so
    a long wait costs one small query per recheck rather than a full read.
    """
    for run_node in run_nodes.values():
        if not _is_held(run_node):
            continue
        tables = datatable_ids(run_node.output_assets or [])
        if tables and table_held(session, tables):
            continue
        counts: dict[str, Any] = run_node.counts or {}
        completed_at = counts.get(_HELD_COMPLETED_AT)
        run_node.status = ManagedPipelineRunStatus.SUCCEEDED.value
        run_node.completed_at = datetime.fromisoformat(completed_at) if completed_at else None
        run_node.counts = dict(counts.get(_HELD_COUNTS) or {})


def withhold_unsealed(run_node: ManagedPipelineRunNode) -> None:
    """Keep control records (a sync job, say) but drop content refs never sealed."""
    from backend.modules.managed_pipelines.runtime.snapshot_access import (
        SNAPSHOT,
        requires_snapshot,
    )

    run_node.output_assets = [
        asset
        for asset in run_node.output_assets or []
        if not (isinstance(asset, dict) and requires_snapshot(asset) and SNAPSHOT not in asset)
    ]


def release_held_for_cancel(run_nodes: dict[str, ManagedPipelineRunNode]) -> None:
    """A cancelled run's held steps never sealed their outputs, so they keep none."""
    for run_node in run_nodes.values():
        if _is_held(run_node):
            withhold_unsealed(run_node)


def has_access_wait(run_nodes: dict[str, ManagedPipelineRunNode]) -> bool:
    return any(_is_held(node) for node in run_nodes.values())


@contextmanager
def border_savepoint(session: Session) -> Iterator[None]:
    """Roll back publication and its pending worker messages together."""
    from backend.modules.managed_pipelines.errors import ManagedPipelineAccessRefreshing
    from backend.modules.ontology.projection.async_runs import (
        POST_COMMIT_MATERIALIZATION_DISPATCHES,
    )
    from backend.modules.ontology.tabular_mapping.property_index_recovery import (
        POST_COMMIT_PROPERTY_INDEX_DISPATCHES,
    )

    pending = {
        key: set(session.info.get(key, ()))
        for key in (POST_COMMIT_MATERIALIZATION_DISPATCHES, POST_COMMIT_PROPERTY_INDEX_DISPATCHES)
    }
    try:
        with session.begin_nested():
            yield
    except ManagedPipelineAccessRefreshing:
        session.info.update(pending)
        raise


def hold_border_for_access(
    session: Session,
    run: ManagedPipelineRun,
    nodes: list[ManagedPipelineRunNode],
    definition_nodes: Mapping[str, ExecutionNode],
) -> None:
    """Keep finished outputs and schedule their publication after classification."""
    from backend.modules.managed_pipelines.ontology import border
    from backend.modules.managed_pipelines.runs import streaming

    held_keys = {
        key
        for kind, _id, key in border.terminal_source_asset_refs(nodes, definition_nodes)
        if kind == AssetKind.DATATABLE
    }
    for node in nodes:
        if node.node_key in held_keys:
            hold_for_access(node)
            session.add(node)
    streaming.enqueue_next_advance(
        run, run.actor_id, delay_seconds=streaming.WAITING_RECHECK_SECONDS
    )
