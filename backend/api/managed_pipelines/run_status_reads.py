"""Read control status without opening historical data snapshots.

Saved counts, errors, fingerprints and outputs remain behind the full run
reader. The editor and history rail need only lifecycle metadata to paint
steps and decide whether editing is locked.
"""

from collections import defaultdict

from sqlmodel import Session, col, select

from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.pipelines.schemas import ManagedPipelineRunNodeRead, ManagedPipelineRunRead
from backend.models.projects.projects import Project


def read_run_statuses(
    session: Session, project: Project, runs: list[ManagedPipelineRun]
) -> list[ManagedPipelineRunRead]:
    """Call only after the route's project, environment and audience checks."""
    if not runs:
        return []
    nodes = session.exec(
        select(ManagedPipelineRunNode).where(
            ManagedPipelineRunNode.project_id == project.id,
            col(ManagedPipelineRunNode.run_id).in_([run.id for run in runs]),
        )
    ).all()
    by_run = defaultdict(list)
    for node in nodes:
        by_run[node.run_id].append(
            ManagedPipelineRunNodeRead.model_validate(node).model_copy(
                update={
                    "input_fingerprints": {},
                    "output_assets": [],
                    "counts": {},
                    "error_samples": [],
                    "skipped_reason": None,
                    "content_withheld_reason": None,
                }
            )
        )
    return [
        ManagedPipelineRunRead.model_validate(run).model_copy(
            update={
                "details_loaded": False,
                "service_identity": None,
                "input_fingerprints": {},
                "output_assets": [],
                "aggregate_counts": {},
                "terminal_error_summary": None,
                "nodes": by_run[run.id],
            }
        )
        for run in runs
    ]
