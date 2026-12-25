"""Partial-run scope selection for managed-pipeline run creation."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineRunStatus,
)
from backend.modules.assets import model_for
from backend.modules.managed_pipelines.definitions.state import (
    definition_nodes,
    rows_to_node_specs,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.typed_io import (
    UpstreamLinkError,
    iter_upstream_links,
)


@dataclass(frozen=True)
class PartialRunScope:
    target_nodes: frozenset[str]
    start_nodes: frozenset[str]
    runnable_node_keys: frozenset[str]
    reused_outputs_by_key: Mapping[str, ManagedPipelineRunNode]
    # Blocking upstreams of the runnable set that neither run in this run nor
    # have a prior successful output to reuse.
    #
    # ADVISORY, not enforced here, and deliberately so: for an operator, "run
    # this node" means run exactly that node against whatever input exists,
    # and nodes are built to handle zero rows (see
    # test_individual_execute_node_run_does_not_pause -- a lone execute gate
    # does a zero-row execute on purpose). Blocking that would break a real
    # workflow. It matters for a caller CHOOSING a scope automatically, where
    # a zero-row pass is a misleading verification signal rather than an
    # operator's intent -- those callers widen to a full run or refuse.
    unsatisfied_upstream_keys: frozenset[str] = frozenset()


def run_scope_for_nodes(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    nodes: Sequence[ManagedPipelineNode],
    target_node_keys: Sequence[str],
    start_node_keys: Sequence[str],
    include_downstream: bool = False,
) -> PartialRunScope:
    targets = frozenset(key.strip() for key in target_node_keys if key.strip())
    starts = frozenset(key.strip() for key in start_node_keys if key.strip())
    if targets and starts:
        raise ManagedPipelineValidationError(
            "target_node_keys and start_node_keys cannot be used together"
        )
    if starts:
        return start_from_run_scope(
            session,
            definition=definition,
            nodes=nodes,
            start_node_keys=list(starts),
            include_downstream=include_downstream,
        )
    return partial_run_scope(nodes, list(targets))


def partial_run_scope(
    nodes: Sequence[ManagedPipelineNode],
    target_node_keys: Sequence[str],
) -> PartialRunScope:
    targets = frozenset(key.strip() for key in target_node_keys if key.strip())
    if not targets:
        return PartialRunScope(
            target_nodes=frozenset(),
            start_nodes=frozenset(),
            runnable_node_keys=frozenset(node.node_key for node in nodes),
            reused_outputs_by_key={},
        )

    by_key = {node.node_key: node for node in nodes}
    missing = sorted(key for key in targets if key not in by_key)
    if missing:
        raise ManagedPipelineValidationError(f"target_node_keys contains unknown nodes: {missing}")

    upstreams_by_key = _upstreams_by_key(nodes)
    runnable: set[str] = set()

    def include_with_upstreams(node_key: str) -> None:
        if node_key in runnable:
            return
        node = by_key[node_key]
        runnable.add(node_key)
        for dep_key in sorted(upstreams_by_key.get(node.node_key, set())):
            if dep_key in by_key:
                include_with_upstreams(dep_key)

    for target in sorted(targets):
        include_with_upstreams(target)

    return PartialRunScope(
        target_nodes=targets,
        start_nodes=frozenset(),
        runnable_node_keys=frozenset(runnable),
        reused_outputs_by_key={},
    )


def start_from_run_scope(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    nodes: Sequence[ManagedPipelineNode],
    start_node_keys: Sequence[str],
    include_downstream: bool = False,
) -> PartialRunScope:
    starts = frozenset(key.strip() for key in start_node_keys if key.strip())
    by_key = {node.node_key: node for node in nodes}
    missing = sorted(key for key in starts if key not in by_key)
    if missing:
        raise ManagedPipelineValidationError(f"start_node_keys contains unknown nodes: {missing}")

    upstream_edges = _upstream_edges(nodes)
    runnable: set[str] = set()

    for start_key in sorted(starts):
        runnable.add(start_key)

    if include_downstream:
        # Run-from-here: everything reachable downstream of the starts joins
        # the runnable set. Their other upstreams may reuse prior outputs, but
        # a node-click never schedules upstream work implicitly.
        #
        # Inverted from upstreams_by_key so this closure uses the SAME edges as
        # the reuse walk above. Reading only ``dependencies`` here would miss
        # nodes wired by a typed {'$upstream': ...} link, leaving them skipped
        # and silently unverified when their upstream is the node being rerun.
        downstreams_by_key: dict[str, set[str]] = {}
        for downstream_key, upstream_keys in upstream_edges.items():
            for upstream_key in upstream_keys:
                downstreams_by_key.setdefault(upstream_key, set()).add(downstream_key)
        frontier = list(starts)
        seen: set[str] = set(starts)
        while frontier:
            current = frontier.pop()
            for downstream_key in sorted(downstreams_by_key.get(current, set())):
                if downstream_key in seen:
                    continue
                seen.add(downstream_key)
                runnable.add(downstream_key)
                frontier.append(downstream_key)

    # One lookup per distinct out-of-scope upstream, memoized: without the
    # memo a node feeding several downstream nodes is re-queried once per
    # dependent. Only a BLOCKING upstream with no prior output is a hole -- an
    # optional dependency is one the downstream node is built to run without.
    checked: dict[str, ManagedPipelineRunNode | None] = {}
    unsatisfied: set[str] = set()
    for node_key in sorted(runnable):
        for dep_key, blocks in sorted(upstream_edges.get(node_key, {}).items()):
            if dep_key not in by_key or dep_key in runnable:
                continue
            if dep_key not in checked:
                checked[dep_key] = latest_successful_node_output(
                    session,
                    definition_id=definition.id,
                    node_key=dep_key,
                )
            if blocks and checked[dep_key] is None:
                unsatisfied.add(dep_key)
    reused = {key: prior for key, prior in checked.items() if prior is not None}

    return PartialRunScope(
        target_nodes=frozenset(),
        start_nodes=starts,
        runnable_node_keys=frozenset(runnable),
        reused_outputs_by_key=reused,
        unsatisfied_upstream_keys=frozenset(unsatisfied),
    )


def unsatisfied_upstreams_for_start(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    start_node_keys: Sequence[str],
    nodes: Sequence[ManagedPipelineNode] | None = None,
) -> frozenset[str]:
    """Required upstreams a ``start_node_keys`` run could neither run nor reuse.

    Empty means the scoped run is safe to start. Non-empty means starting it
    would execute the requested nodes on missing input, so the caller has to
    widen to a full run or refuse. Raises ``ManagedPipelineValidationError``
    for unknown node keys. Pass ``nodes`` when the caller already has them
    loaded to save a read.
    """

    scope = start_from_run_scope(
        session,
        definition=definition,
        nodes=definition_nodes(session, definition.id) if nodes is None else nodes,
        start_node_keys=list(start_node_keys),
        include_downstream=True,
    )
    return scope.unsatisfied_upstream_keys


def latest_successful_node_output(
    session: Session,
    *,
    definition_id: uuid.UUID,
    node_key: str,
) -> ManagedPipelineRunNode | None:
    candidates = session.exec(
        select(ManagedPipelineRunNode)
        .where(ManagedPipelineRunNode.definition_id == definition_id)
        .where(ManagedPipelineRunNode.node_key == node_key)
        .where(ManagedPipelineRunNode.status == ManagedPipelineRunStatus.SUCCEEDED.value)
        # A reused node has the producer's immutable receipt, not one issued
        # to itself. Reuse the actual producer so a second partial run does not
        # point its receipt at an intermediate copy.
        .where(
            func.coalesce(
                col(ManagedPipelineRunNode.input_fingerprints)["run_scope"].as_string(), ""
            )
            != "start_from_node"
        )
        .order_by(
            col(ManagedPipelineRunNode.completed_at).desc(),
            col(ManagedPipelineRunNode.updated_at).desc(),
        )
        .limit(10)
    ).all()
    for candidate in candidates:
        if _output_reusable_for_start_from_node(session, candidate):
            return candidate
    return None


def _output_reusable_for_start_from_node(
    session: Session,
    candidate: ManagedPipelineRunNode,
) -> bool:
    output_assets = candidate.output_assets or []
    if not output_assets:
        return False
    if session.get(ManagedPipelineRun, candidate.run_id) is None:
        return False
    # A run a merge brought to Main can name an output the merge left behind
    # (an uncommitted table); reusing it would feed downstream nodes nothing.
    return all(_output_visible(session, asset) for asset in output_assets)


def _output_visible(session: Session, asset: Any) -> bool:
    if not isinstance(asset, dict) or not asset.get("asset_kind") or not asset.get("asset_id"):
        return True
    try:
        model = model_for(str(asset["asset_kind"]))
        asset_id = uuid.UUID(str(asset["asset_id"]))
    except (KeyError, ValueError):
        return True
    if not hasattr(model, "project_branch_id"):
        return True
    return visible_scoped_row_or_none(session, model, asset_id) is not None


def _upstream_edges(nodes: Sequence[ManagedPipelineNode]) -> dict[str, dict[str, bool]]:
    """``node_key -> {upstream_key: blocks}`` from one graph walk.

    ``blocks`` mirrors ``dependency_blocked_reason``: a dependency marked
    not-required, or one that does not stop downstream on failure, is one the
    node is built to run without, so a missing prior output for it is not a
    hole. A typed upstream link always blocks -- the node reads that
    upstream's rows -- so it ORs on regardless of how a matching dependency
    row is flagged.
    """
    node_specs = rows_to_node_specs(nodes)
    edges: dict[str, dict[str, bool]] = {node.node_key: {} for node in nodes}
    for node in node_specs:
        for dep in node.dependencies or []:
            if isinstance(dep, Mapping):
                raw_dep_key = dep.get("node_key")
                required = bool(dep.get("required", True))
                on_failure = str(dep.get("on_failure") or "stop_downstream")
            else:
                raw_dep_key = getattr(dep, "node_key", None)
                required = bool(getattr(dep, "required", True))
                on_failure = str(getattr(dep, "on_failure", None) or "stop_downstream")
            dep_key = str(raw_dep_key or "").strip()
            if not dep_key:
                continue
            node_edges = edges.setdefault(node.node_key, {})
            blocks = required and on_failure == "stop_downstream"
            node_edges[dep_key] = node_edges.get(dep_key, False) or blocks
    try:
        for downstream, upstream_key in iter_upstream_links(node_specs):
            edges.setdefault(downstream.node_key, {})[upstream_key] = True
    except UpstreamLinkError as exc:
        raise ManagedPipelineValidationError(str(exc)) from exc
    return edges


def _upstreams_by_key(nodes: Sequence[ManagedPipelineNode]) -> dict[str, set[str]]:
    return {key: set(upstreams) for key, upstreams in _upstream_edges(nodes).items()}


__all__ = [
    "PartialRunScope",
    "latest_successful_node_output",
    "partial_run_scope",
    "run_scope_for_nodes",
    "start_from_run_scope",
    "unsatisfied_upstreams_for_start",
]
