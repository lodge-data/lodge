"""Batched, access-filtered collaboration summaries for the project branch catalog.

Powers both the team branch board (author, last activity, live agent/run state,
compact change breakdown, cross-branch overlaps) and in-context "active branches
editing this resource" indicators without N+1 queries or bypassing record-level
access checks.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import case, func, or_
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.communications.agent_goals import ConversationAgentGoal
from backend.models.project_branches import (
    BRANCH_RUN_STATUSES,
    ProjectBranch,
    ProjectBranchChange,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.modules.project_branches.review_access import ChangeAccess

#: Non-entity authored kinds surfaced in in-context "branches editing this"
#: indicators and cross-branch overlap detection.
COLLAB_AUTHORED_KINDS = frozenset(
    {
        "app_workspace",
        "workflow_automation",
        "entity_type",
        "relationship_type",
        "ontology_operation",
        "ontology_schema",
        "function",
        "operational_rule",
        "site_model",
        "transform",
        "document_workspace",
        "spreadsheet_workspace",
        "network_workspace",
        "ontology_workspace",
        "tabular_ontology_mapping",
    }
)

_MAX_TOUCHED_RESOURCES_PER_BRANCH = 25
_ACTIVE_BRANCH_STATUSES = frozenset({"active", "merging", "deleting"})


def _author_names(session: Session, branches: Sequence[ProjectBranch]) -> dict[uuid.UUID, str]:
    author_ids = {branch.created_by for branch in branches if branch.created_by is not None}
    if not author_ids:
        return {}
    rows = session.exec(
        select(User.id, User.display_name, User.email).where(col(User.id).in_(author_ids))
    ).all()
    names: dict[uuid.UUID, str] = {}
    for user_id, display_name, email in rows:
        label = (display_name or "").strip() or (email or "").strip()
        if label:
            names[user_id] = label
    return names


def _change_stats(
    session: Session,
    branch_ids: Sequence[uuid.UUID],
) -> tuple[dict[uuid.UUID, dict[str, int]], dict[uuid.UUID, int], dict[uuid.UUID, datetime]]:
    if not branch_ids:
        return {}, {}, {}
    uncommitted_expr = case(
        (
            or_(
                col(ProjectBranchChange.committed_fingerprint).is_(None),
                col(ProjectBranchChange.after_fingerprint).is_distinct_from(
                    col(ProjectBranchChange.committed_fingerprint)
                ),
            ),
            1,
        ),
        else_=0,
    )
    rows = session.execute(
        sa_select(
            col(ProjectBranchChange.branch_id),
            col(ProjectBranchChange.resource_kind),
            func.count(col(ProjectBranchChange.id)),
            func.sum(uncommitted_expr),
            func.max(col(ProjectBranchChange.updated_at)),
        )
        .where(col(ProjectBranchChange.branch_id).in_(branch_ids))
        .group_by(
            col(ProjectBranchChange.branch_id),
            col(ProjectBranchChange.resource_kind),
        )
    ).all()

    counts_by_branch: dict[uuid.UUID, dict[str, int]] = defaultdict(dict)
    uncommitted_by_branch: dict[uuid.UUID, int] = defaultdict(int)
    latest_by_branch: dict[uuid.UUID, datetime] = {}
    for branch_id, resource_kind, count, uncommitted, max_updated in rows:
        counts_by_branch[branch_id][str(resource_kind)] = int(count or 0)
        uncommitted_by_branch[branch_id] += int(uncommitted or 0)
        if max_updated is not None:
            prev = latest_by_branch.get(branch_id)
            if prev is None or max_updated > prev:
                latest_by_branch[branch_id] = max_updated
    return counts_by_branch, uncommitted_by_branch, latest_by_branch


def _commit_stats(
    session: Session,
    branch_ids: Sequence[uuid.UUID],
) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, datetime]]:
    if not branch_ids:
        return {}, {}
    rows = session.exec(
        select(
            col(ProjectBranchCommit.branch_id),
            func.count(col(ProjectBranchCommit.id)),
            func.max(col(ProjectBranchCommit.created_at)),
        )
        .where(col(ProjectBranchCommit.branch_id).in_(branch_ids))
        .group_by(col(ProjectBranchCommit.branch_id))
    ).all()
    counts: dict[uuid.UUID, int] = {}
    latest: dict[uuid.UUID, datetime] = {}
    for branch_id, count, max_created in rows:
        counts[branch_id] = int(count or 0)
        if max_created is not None:
            latest[branch_id] = max_created
    return counts, latest


def _active_runs(
    session: Session,
    branch_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, str]:
    if not branch_ids:
        return {}
    rows = session.exec(
        select(ProjectBranchMergeRun.branch_id, ProjectBranchMergeRun.action)
        .where(
            col(ProjectBranchMergeRun.branch_id).in_(branch_ids),
            col(ProjectBranchMergeRun.status).notin_(BRANCH_RUN_STATUSES.terminal),
        )
        .order_by(col(ProjectBranchMergeRun.created_at).desc())
    ).all()
    active: dict[uuid.UUID, str] = {}
    for branch_id, action in rows:
        active.setdefault(branch_id, str(action))
    return active


def _active_agent_counts(
    session: Session,
    *,
    project_id: uuid.UUID,
    branch_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, int]:
    if not branch_ids:
        return {}
    rows = session.exec(
        select(
            col(ConversationAgentGoal.project_branch_id),
            func.count(col(ConversationAgentGoal.id)),
        )
        .where(
            ConversationAgentGoal.project_id == project_id,
            col(ConversationAgentGoal.project_branch_id).in_(branch_ids),
            col(ConversationAgentGoal.status).in_(("active", "completion_pending")),
        )
        .group_by(col(ConversationAgentGoal.project_branch_id))
        .execution_options(include_all_project_branches=True)
    ).all()
    return {
        branch_id: int(count or 0)
        for branch_id, count in rows
        if branch_id is not None and count
    }


def _visible_touched_resources(
    session: Session,
    active_branches: Sequence[ProjectBranch],
) -> tuple[dict[uuid.UUID, list[dict[str, Any]]], dict[uuid.UUID, list[str]]]:
    if not active_branches:
        return {}, {}
    branch_by_id = {branch.id: branch for branch in active_branches}
    rows = session.exec(
        select(ProjectBranchChange)
        .where(
            col(ProjectBranchChange.branch_id).in_(list(branch_by_id)),
            col(ProjectBranchChange.resource_kind).in_(COLLAB_AUTHORED_KINDS),
        )
        .order_by(col(ProjectBranchChange.updated_at).desc())
    ).all()

    grouped_raw: dict[uuid.UUID, list[ProjectBranchChange]] = defaultdict(list)
    for row in rows:
        grouped_raw[row.branch_id].append(row)

    touched_by_branch: dict[uuid.UUID, list[dict[str, Any]]] = {}
    # Map (resource_kind, logical_resource_id) -> set of active branch IDs touching it.
    owners_by_resource: dict[tuple[str, uuid.UUID], set[uuid.UUID]] = defaultdict(set)

    for branch_id, branch_rows in grouped_raw.items():
        branch = branch_by_id[branch_id]
        visible_rows, _hidden = ChangeAccess(session, branch).visible(branch_rows)
        serialized: list[dict[str, Any]] = []
        for change in visible_rows:
            if branch.status == "active":
                owners_by_resource[(change.resource_kind, change.logical_resource_id)].add(
                    branch_id
                )
            if len(serialized) < _MAX_TOUCHED_RESOURCES_PER_BRANCH:
                serialized.append(
                    {
                        "resource_kind": change.resource_kind,
                        "resource_id": change.resource_id,
                        "logical_resource_id": change.logical_resource_id,
                        "display_name": change.display_name,
                        "change_type": change.change_type,
                    }
                )
        touched_by_branch[branch_id] = serialized

    overlaps_by_branch: dict[uuid.UUID, set[str]] = defaultdict(set)
    for touching_ids in owners_by_resource.values():
        if len(touching_ids) < 2:
            continue
        for branch_id in touching_ids:
            for peer_id in touching_ids:
                if peer_id != branch_id:
                    overlaps_by_branch[branch_id].add(branch_by_id[peer_id].name)

    return touched_by_branch, {
        branch_id: sorted(names) for branch_id, names in overlaps_by_branch.items()
    }


def summarize_project_branches(
    session: Session,
    *,
    project_id: uuid.UUID,
    branches: Sequence[ProjectBranch],
) -> dict[uuid.UUID, dict[str, Any]]:
    """Return collaboration metadata keyed by branch id for ``list_branches``."""

    if not branches:
        return {}

    all_ids = [branch.id for branch in branches]
    active_branches = [branch for branch in branches if branch.status in _ACTIVE_BRANCH_STATUSES]
    active_ids = [branch.id for branch in active_branches]

    author_names = _author_names(session, branches)
    change_counts, uncommitted_counts, latest_change = _change_stats(session, active_ids)
    commit_counts, latest_commit = _commit_stats(session, all_ids)
    active_runs = _active_runs(session, active_ids)
    active_agents = _active_agent_counts(session, project_id=project_id, branch_ids=active_ids)
    touched, overlaps = _visible_touched_resources(session, active_branches)

    summaries: dict[uuid.UUID, dict[str, Any]] = {}
    for branch in branches:
        counts = change_counts.get(branch.id, {})
        timestamps = [
            ts
            for ts in (
                branch.updated_at,
                latest_change.get(branch.id),
                latest_commit.get(branch.id),
            )
            if ts is not None
        ]
        summaries[branch.id] = {
            "created_by": branch.created_by,
            "created_by_name": (
                author_names.get(branch.created_by) if branch.created_by is not None else None
            ),
            "last_activity_at": max(timestamps) if timestamps else branch.updated_at,
            "total_changes": sum(counts.values()),
            "uncommitted_changes": uncommitted_counts.get(branch.id, 0),
            "commit_count": commit_counts.get(branch.id, 0),
            "change_counts": counts,
            "active_run_action": active_runs.get(branch.id),
            "active_agent_count": active_agents.get(branch.id, 0),
            "touched_resources": touched.get(branch.id, []),
            "overlapping_branch_names": overlaps.get(branch.id, []),
        }
    return summaries


__all__ = [
    "COLLAB_AUTHORED_KINDS",
    "summarize_project_branches",
]
