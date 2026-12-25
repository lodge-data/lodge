"""How wide the post-edit verification run has to be.

An agent repairing one step resends the whole graph, so "the payload named
this node" is not the same as "this node changed". Re-running the untouched
steps is what makes a one-line repair pay for a slow ``agent_run`` node all
over again, which is the whole cost of a downstream debugging loop.

Change detection compares the definition's stored node rows BEFORE the update
against the stored rows AFTER it. Both sides are post-normalization, so the
answer is exact: diffing the agent's raw payload against stored rows instead
would miss an edit that only ``normalize_draft_node_specs`` introduces, and
silently drop that node from verification. It also catches carried nodes the
payload never mentioned -- a deleted step changes its dependents' rows.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

# node_type, display_name, enabled, config, dependencies -- everything that
# decides what a node does at run time. ``position`` is excluded: moving a
# node on the canvas changes nothing about its execution.
NodeExecutionFingerprint = tuple[Any, ...]


def _normalized_dependencies(raw: Any) -> list[dict[str, Any]]:
    """Dependency rows in a stable order, so a reordered list is not a change."""
    deps = [dict(dep) for dep in raw or [] if isinstance(dep, dict)]
    return sorted(deps, key=lambda item: str(item.get("node_key") or ""))


def _fingerprint(row: Any) -> NodeExecutionFingerprint:
    return (
        row.node_type,
        row.display_name or row.node_key,
        bool(row.enabled),
        dict(row.config or {}),
        _normalized_dependencies(row.dependencies),
    )


def node_execution_fingerprints(rows: Sequence[Any]) -> dict[str, NodeExecutionFingerprint]:
    """Snapshot stored nodes so they stay comparable after the rows are replaced.

    ``update_pipeline_definition`` deletes and recreates every node row, so the
    caller has to take this before the update or it has nothing left to
    compare against.
    """
    return {row.node_key: _fingerprint(row) for row in rows}


def changed_node_keys(
    before: dict[str, NodeExecutionFingerprint],
    after_rows: Sequence[Any],
) -> set[str]:
    """Which stored nodes the update actually altered, plus any it added."""
    return {
        row.node_key
        for row in after_rows
        if before.get(row.node_key) != _fingerprint(row)
    }


def verification_start_node_keys(
    session: Any,
    *,
    definition: Any,
    changed_keys: set[str],
) -> list[str]:
    """Scope the post-edit verification run to the steps the edit can affect.

    Returns the changed steps when every required upstream they depend on has
    a successful output to reuse, so verification costs only the repaired step
    and its downstream. Returns ``[]`` (a full run) when nothing changed, or
    when any required upstream has no reusable output: those upstreams would
    be created ``skipped`` and the repaired step would run on missing input,
    which reads as a fresh failure and sends the repair loop chasing the wrong
    node.
    """
    if not changed_keys:
        return []
    from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
    from backend.modules.managed_pipelines.runs.scope import unsatisfied_upstreams_for_start

    try:
        unsatisfied = unsatisfied_upstreams_for_start(
            session,
            definition=definition,
            start_node_keys=sorted(changed_keys),
        )
    except ManagedPipelineValidationError:
        return []
    if unsatisfied:
        return []
    return sorted(changed_keys)


__all__ = [
    "changed_node_keys",
    "node_execution_fingerprints",
    "verification_start_node_keys",
]
