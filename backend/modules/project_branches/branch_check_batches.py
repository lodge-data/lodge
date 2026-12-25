"""Bounded working sets for readiness checks on mixed branch commits."""

from __future__ import annotations

import re
import uuid
from collections import Counter
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.models.project_branches import ProjectBranch, ProjectBranchCommit
from backend.modules.project_branches.branch_conflicts import BranchConflict
from backend.modules.project_branches.branches import summarize_branch_changes
from backend.modules.project_branches.commit_tree import commit_tree, tree_sql

CHECK_BATCH_SIZE = 1_000


def check_commit_batches(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit | None,
    check: Callable[..., tuple[dict[str, Any], list[BranchConflict]]],
    *,
    checkpoint: Callable[[], None] | None = None,
    publish_progress: Callable[[str, int, int, int], None] | None = None,
) -> tuple[dict[str, Any], list[BranchConflict]]:
    """Evaluate every row, retaining complete conflict records across batches."""

    cursor = None
    total = 0
    merged: dict[str, dict[str, Any]] = {}
    conflicts: list[BranchConflict] = []
    first = True
    while True:
        if checkpoint is not None:
            checkpoint()
        entries = (
            commit_tree(session, commit, after_key=cursor, limit=CHECK_BATCH_SIZE)
            if commit is not None
            else []
        )
        if not entries and not first:
            break
        report, batch_conflicts = check(
            session, branch, commit, entries, include_global_checks=first
        )
        conflicts.extend(batch_conflicts)
        total += len(entries)
        if publish_progress is not None:
            publish_progress("checks", total, 0, total)
        merge_checks(merged, report["checks"])
        first = False
        if not entries:
            break
        cursor = (entries[-1].resource_kind, entries[-1].resource_id)
        for entry in entries:
            session.expunge(entry)
        del entries
    return finish_report(session, branch, commit, merged, conflicts, total)


def merge_checks(merged: dict[str, dict[str, Any]], checks: list[dict[str, Any]]) -> None:
    """Fold one batch's checks into ``merged``: counts add up, a failure wins."""

    for item in checks:
        name = item["name"]
        previous = merged.get(name)
        if previous is None:
            merged[name] = dict(item)
            continue
        count = previous.get("count", 0) + item.get("count", 0)
        auto = previous.get("auto_skippable", 0) + item.get("auto_skippable", 0)
        examples = [*previous.get("examples", []), *item.get("examples", [])][:5]
        if (item["status"] == "failed" and previous["status"] != "failed") or (
            not previous.get("count") and item.get("count")
        ):
            previous.update(item)
        if count:
            previous["count"] = count
            previous["detail"] = re.sub(r"^\d+", str(count), previous["detail"])
        if auto:
            previous["auto_skippable"] = auto
        if examples:
            previous["examples"] = examples


def finish_report(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit | None,
    merged: dict[str, dict[str, Any]],
    conflicts: list[BranchConflict],
    total: int,
) -> tuple[dict[str, Any], list[BranchConflict]]:
    """The verdict of merged batch checks over a tree of ``total`` entries."""

    merged["committed_changes"] = {
        "name": "committed_changes",
        "status": "passed" if total else "failed",
        "detail": f"{total} committed changes" if total else "No committed changes",
    }
    summary = summarize_branch_changes(session, branch)["by_state"]
    return {
        "ready": all(item["status"] == "passed" for item in merged.values()),
        "commit_id": str(commit.id) if commit is not None else None,
        "committed_count": total,
        "staged_count": summary.get("staged", 0),
        "untracked_count": summary.get("untracked", 0),
        "modified_count": summary.get("modified", 0),
        "checks": list(merged.values()),
        "conflict_summary": {
            "total": len(conflicts),
            "auto_skippable": sum(item.auto_skippable for item in conflicts),
            "by_reason": dict(Counter(item.reason for item in conflicts)),
        },
    }, conflicts


def committed_endpoint_ids(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit | None,
    ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    if commit is None or not ids:
        return set()
    entity_on_branch = branch_owned_sql("entity", param="branch_id", table="entities")
    tree, params = tree_sql(commit)
    return set(
        session.execute(
            text(f"""
        SELECT entry.resource_id FROM {tree} AS entry
        JOIN entities AS entity ON entity.id=entry.resource_id
          AND entity.project_id=:project_id AND {entity_on_branch}
        WHERE entry.resource_kind='entity'
          AND entry.resource_id = ANY(CAST(:ids AS uuid[]))
    """),
            {
                **params,
                "project_id": branch.project_id,
                "branch_id": branch.id,
                "ids": list(ids),
            },
        ).scalars()
    )


def deletion_dependencies(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit | None,
    *,
    entity_ids: list[uuid.UUID] | None = None,
) -> tuple[int, list[str]]:
    """Count global dependencies once, so a shared relationship is not counted twice.

    ``entity_ids`` limits the deletions checked to those entity entries.
    """

    if commit is None or entity_ids == []:
        return 0, []
    main_relationship = main_owned_sql("relationship", table="entity_relationships")
    tree, params = tree_sql(commit)
    only = "" if entity_ids is None else "AND resource_id = ANY(CAST(:only_ids AS uuid[]))"
    count, examples = session.execute(
        text(f"""
        WITH deleted AS MATERIALIZED (
            SELECT resource_id, logical_resource_id, details
            FROM {tree} AS entry
            WHERE resource_kind='entity' AND change_type='deleted' {only}
        ), missing(value) AS MATERIALIZED (
            SELECT matched.relationship_type || ': ' || matched.id::text
            FROM (
                SELECT relationship.id, relationship.relationship_type
                FROM entity_relationships AS relationship
                JOIN deleted ON deleted.logical_resource_id=relationship.from_entity_id
                WHERE relationship.project_id=:project_id
                  AND {main_relationship}
                UNION
                SELECT relationship.id, relationship.relationship_type
                FROM entity_relationships AS relationship
                JOIN deleted ON deleted.logical_resource_id=relationship.to_entity_id
                WHERE relationship.project_id=:project_id
                  AND {main_relationship}
            ) AS matched
            WHERE NOT EXISTS (
                SELECT 1 FROM {tree} AS entry
                WHERE entry.resource_kind='relationship'
                  AND entry.logical_resource_id=matched.id
              )
            UNION ALL
            SELECT 'keeper: ' || coalesce(details->>'dedup_keeper_name',
                                          details->>'dedup_keeper_id')
            FROM deleted
            WHERE coalesce(details->>'dedup_keeper_id', '') <> ''
              AND NOT EXISTS (
                SELECT 1 FROM {tree} AS entry
                WHERE entry.resource_kind='entity'
                  AND entry.resource_id::text=deleted.details->>'dedup_keeper_id'
              )
        )
        SELECT (SELECT count(*) FROM missing),
               ARRAY(SELECT value FROM missing ORDER BY value LIMIT 5)
    """),
        {**params, "project_id": branch.project_id, "only_ids": entity_ids},
    ).one()
    return int(count), list(examples)
