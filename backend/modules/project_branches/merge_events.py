"""Domain events emitted after a committed project-branch promotion."""

from __future__ import annotations

from sqlmodel import Session

from backend.core.ontology.branch_scope import main_branch_scope_for_promotion
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.modules.assets import AssetKind
from backend.modules.events import emit_domain_event
from backend.modules.project_branches.branch_runs import requested_via_audit
from backend.modules.project_branches.merge_entries import BranchCommitEntryView


def emit_main_merge_event(
    session: Session,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit: ProjectBranchCommit,
    change: BranchCommitEntryView,
) -> None:
    """Queue Main-scoped derived-index refresh after one asset is promoted."""

    try:
        kind = AssetKind(change.resource_kind)
    except ValueError:
        return
    with main_branch_scope_for_promotion(session):
        emit_domain_event(
            session,
            "asset.branch_merged",
            actor_id=run.requested_by,
            asset_kind=kind.value,
            asset_id=change.logical_resource_id,
            project_id=branch.project_id,
            tenant_id=branch.tenant_id,
            payload={
                "branch_id": str(branch.id),
                "branch_commit_id": str(commit.id),
                **requested_via_audit(run),
            },
        )


__all__ = ["emit_main_merge_event"]
