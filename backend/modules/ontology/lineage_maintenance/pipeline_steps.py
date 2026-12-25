"""Backfill pipeline step lineage for runs recorded before ``runs`` edges existed.

Earlier runs recorded ``pipeline -produces-> output`` for every output, next to
the step asset's own ``step -produces-> output``. The graph then showed the
pipeline and its own transform as two parallel producers of one table. This
pass rewrites history to what each run actually did, from the run's own node
records and the definition version it executed:

- record ``pipeline -runs-> step`` for each step the run executed, with the
  same locator live finalization uses, so the pass is idempotent with it;
- delete a ``pipeline -produces-> output`` edge only when a ``produces`` edge
  from that node's step to the same output is on record. An output nothing
  else accounts for keeps its pipeline edge.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.assets.edges import AssetEdge
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.modules.assets import AssetKind
from backend.modules.lineage.service.edges import delete_edges
from backend.modules.managed_pipelines.definitions.snapshots import definition_nodes_for_run
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runs import step_lineage
from backend.modules.managed_pipelines.service import run_nodes_for_run

_LINEAGE_RUN_STATUSES = (
    ManagedPipelineRunStatus.SUCCEEDED.value,
    ManagedPipelineRunStatus.FAILED.value,
    ManagedPipelineRunStatus.BLOCKED.value,
    ManagedPipelineRunStatus.AWAITING_APPROVAL.value,
)

DefinitionNodes = dict[str, ExecutionNode]


@dataclass(frozen=True)
class PipelineStepLineageBackfillResult:
    runs_scanned: int
    runs_edges_recorded: int
    produces_edges_retired: int
    dry_run: bool


def backfill_pipeline_step_lineage(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    dry_run: bool = False,
    batch_size: int = 200,
) -> PipelineStepLineageBackfillResult:
    """Derive ``runs`` edges from past runs and retire redundant pipeline edges.

    Commits once per batch of runs. A dry run writes nothing: it counts the
    ``runs`` edges each run should carry and the pipeline edges it would delete.
    """
    batch_size = max(1, int(batch_size))
    definitions: dict[tuple[uuid.UUID, int], DefinitionNodes] = {}
    runs_scanned = runs_recorded = retired = 0
    after: uuid.UUID | None = None
    while True:
        runs = _run_batch(
            session, tenant_id=tenant_id, project_id=project_id, after=after, limit=batch_size
        )
        if not runs:
            break
        by_branch: dict[uuid.UUID | None, list[ManagedPipelineRun]] = defaultdict(list)
        for run in runs:
            by_branch[run.project_branch_id].append(run)
        for branch_id, branch_runs in by_branch.items():
            # The ambient scope decides which edges a run sees and may delete.
            with selected_branch_scope(branch_id):
                output_edges = _pipeline_output_edges_by_run(session, branch_runs)
                for run in branch_runs:
                    recorded, removed = _backfill_run(
                        session, run, output_edges.get(run.id, []), definitions, dry_run=dry_run
                    )
                    runs_scanned += 1
                    runs_recorded += recorded
                    retired += removed
        if not dry_run:
            session.commit()
        after = runs[-1].id
        if len(runs) < batch_size:
            break
    return PipelineStepLineageBackfillResult(
        runs_scanned=runs_scanned,
        runs_edges_recorded=runs_recorded,
        produces_edges_retired=retired,
        dry_run=dry_run,
    )


def _run_batch(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    after: uuid.UUID | None,
    limit: int,
) -> list[ManagedPipelineRun]:
    stmt = (
        select(ManagedPipelineRun)
        .where(col(ManagedPipelineRun.status).in_(_LINEAGE_RUN_STATUSES))
        .order_by(col(ManagedPipelineRun.id))
        .limit(limit)
        # Every branch's runs: each one is processed inside its own scope.
        .execution_options(include_all_project_branches=True)
    )
    if tenant_id is not None:
        stmt = stmt.where(ManagedPipelineRun.tenant_id == tenant_id)
    if project_id is not None:
        stmt = stmt.where(ManagedPipelineRun.project_id == project_id)
    if after is not None:
        stmt = stmt.where(col(ManagedPipelineRun.id) > after)
    return list(session.exec(stmt).all())


def _pipeline_output_edges_by_run(
    session: Session,
    runs: list[ManagedPipelineRun],
) -> dict[uuid.UUID, list[AssetEdge]]:
    """Every pipeline ``produces`` edge the batch's runs recorded, by run.

    One query per batch, probing the upstream index once per pipeline; the
    run is read from each edge's locator in Python.
    """
    run_ids = {str(run.id): run.id for run in runs}
    edges = session.exec(
        select(AssetEdge)
        .where(AssetEdge.upstream_kind == AssetKind.WORKFLOW_AUTOMATION.value)
        .where(col(AssetEdge.upstream_id).in_({run.definition_id for run in runs}))
        .where(AssetEdge.edge_type == step_lineage.PRODUCES_EDGE_TYPE)
        .order_by(col(AssetEdge.id))
    ).all()
    by_run: dict[uuid.UUID, list[AssetEdge]] = defaultdict(list)
    for edge in edges:
        run_id = run_ids.get(str((edge.locator or {}).get("run_id")))
        if run_id is not None:
            by_run[run_id].append(edge)
    return by_run


def _backfill_run(
    session: Session,
    run: ManagedPipelineRun,
    output_edges: list[AssetEdge],
    definitions: dict[tuple[uuid.UUID, int], DefinitionNodes],
    *,
    dry_run: bool,
) -> tuple[int, int]:
    if (run.input_fingerprints or {}).get("test_run"):
        return 0, 0
    # Finalization records lineage for a succeeded run, or for one held at the
    # ontology border; the latter is visible as the edges it left.
    if run.status != ManagedPipelineRunStatus.SUCCEEDED.value and not output_edges:
        return 0, 0
    key = (run.definition_id, run.definition_version)
    if key not in definitions:
        definitions[key] = definition_nodes_for_run(session, run)
    steps = step_lineage.steps_for_run(
        session, run, run_nodes_for_run(session, run.id), definitions[key]
    )
    recorded = step_lineage.record_runs_edges(session, run, steps, dry_run=dry_run)
    keyed = [
        (
            edge.id,
            step_lineage.output_key(
                (edge.locator or {}).get("node_key"),
                (AssetKind(edge.downstream_kind), edge.downstream_id),
            ),
        )
        for edge in output_edges
    ]
    accounted = step_lineage.step_accounted_outputs(session, run, steps, [key for _, key in keyed])
    retire = [edge_id for edge_id, key in keyed if key in accounted]
    if dry_run:
        return recorded, len(retire)
    return recorded, delete_edges(session, retire)


__all__ = [
    "PipelineStepLineageBackfillResult",
    "backfill_pipeline_step_lineage",
]
