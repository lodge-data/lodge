"""Small result and conflict helpers for graph-scale branch checks."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_fingerprint import IDENTITY_COLUMNS
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.branch_conflicts import (
    ALREADY_ABSENT_FROM_MAIN,
    ALREADY_IN_MAIN,
    AUTO_SKIPPABLE,
    BranchConflict,
)
from backend.modules.project_branches.commit_tree import tree_sql


def already_absent_graph_deletions(
    session: Session,
    commit: ProjectBranchCommit,
) -> list[BranchConflict]:
    """Return stable-id graph tombstones whose Main target is already absent."""

    main_entity = main_owned_sql("main_entity", table="entities")
    main_relationship = main_owned_sql("main_relationship", table="entity_relationships")
    tree, params = tree_sql(commit)
    rows = session.execute(
        text(
            f"""
            SELECT change.id,
                   entry.resource_kind,
                   entry.resource_id,
                   entry.display_name
              FROM {tree} AS entry
              JOIN project_branch_changes AS change
                ON change.branch_id = entry.branch_id
               AND change.resource_kind = entry.resource_kind
               AND change.resource_id = entry.resource_id
         LEFT JOIN entities AS main_entity
                ON entry.resource_kind = 'entity'
               AND main_entity.id = entry.logical_resource_id
               AND main_entity.project_id = entry.project_id
               AND {main_entity}
         LEFT JOIN entity_relationships AS main_relationship
                ON entry.resource_kind = 'relationship'
               AND main_relationship.id = entry.logical_resource_id
               AND main_relationship.project_id = entry.project_id
               AND {main_relationship}
             WHERE entry.resource_kind IN ('entity', 'relationship')
               AND entry.change_type = 'deleted'
               AND entry.resource_id = entry.logical_resource_id
               AND main_entity.id IS NULL
               AND main_relationship.id IS NULL
            """
        ),
        params,
    ).all()
    return [
        BranchConflict(
            change_id=change_id,
            resource_kind=resource_kind,
            resource_id=resource_id,
            display_name=display_name,
            reason=ALREADY_ABSENT_FROM_MAIN,
            detail="Main already omits this deleted resource",
        )
        for change_id, resource_kind, resource_id, display_name in rows
    ]


def relationship_conflicts(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
) -> list[BranchConflict]:
    main_row = main_owned_sql("main_row", table="entity_relationships")
    tree, params = tree_sql(commit)
    rows = session.execute(
        text(
            f"""
            SELECT DISTINCT change.id, branch_row.id, branch_row.relationship_type
            FROM {tree} AS entry
            JOIN project_branch_changes AS change
              ON change.branch_id = entry.branch_id
             AND change.resource_kind = entry.resource_kind
             AND change.resource_id = entry.resource_id
            JOIN entity_relationships AS branch_row ON branch_row.id = entry.resource_id
            LEFT JOIN project_branch_changes AS from_copy
              ON from_copy.branch_id = entry.branch_id
             AND from_copy.project_id = entry.project_id
             AND from_copy.resource_kind = 'entity'
             AND from_copy.resource_id = branch_row.from_entity_id
            LEFT JOIN project_branch_changes AS to_copy
              ON to_copy.branch_id = entry.branch_id
             AND to_copy.project_id = entry.project_id
             AND to_copy.resource_kind = 'entity'
             AND to_copy.resource_id = branch_row.to_entity_id
            JOIN entity_relationships AS main_row
              ON main_row.project_id = :project_id
             AND {main_row}
             AND main_row.from_entity_id = coalesce(from_copy.logical_resource_id,
                                                    branch_row.from_entity_id)
             AND main_row.to_entity_id = coalesce(to_copy.logical_resource_id,
                                                  branch_row.to_entity_id)
             AND main_row.relationship_type = branch_row.relationship_type
             AND (to_jsonb(main_row) - CAST(:identity_columns AS text[]))
                 = (to_jsonb(branch_row) - CAST(:identity_columns AS text[]))
            WHERE entry.resource_kind = 'relationship'
              AND entry.change_type <> 'deleted'
            """
        ),
        {
            **params,
            "project_id": branch.project_id,
            # Endpoint equality is checked above after copy-on-write resolution.
            "identity_columns": sorted(IDENTITY_COLUMNS | {"from_entity_id", "to_entity_id"}),
        },
    ).all()
    return [
        BranchConflict(
            change_id=change_id,
            resource_kind="relationship",
            resource_id=resource_id,
            display_name=relationship_type,
            reason=ALREADY_IN_MAIN,
            detail="Main already records this exact relationship",
        )
        for change_id, resource_id, relationship_type in rows
    ]


def committed_tables(
    session: Session,
    entries: list[ProjectBranchCommitEntry],
) -> list[DataTable]:
    ids = {entry.resource_id for entry in entries if entry.resource_kind == "datatable"}
    return (
        list(session.exec(select(DataTable).where(col(DataTable.id).in_(ids))).all()) if ids else []
    )


def count_examples(
    session: Session,
    query: str,
    params: dict[str, Any],
) -> tuple[int, list[str]]:
    count, examples = session.execute(
        text(
            f"""
            WITH matches(value) AS ({query})
            SELECT count(*), coalesce((array_agg(value::text))[1:5], ARRAY[]::text[])
            FROM matches
            """
        ),
        params,
    ).one()
    return int(count or 0), list(examples or [])


def conflict_check(
    name: str,
    conflicts: list[BranchConflict],
    passed_detail: str,
    failed_detail: str,
) -> dict[str, Any]:
    blocking = [item for item in conflicts if item.reason not in AUTO_SKIPPABLE]
    if conflicts and not blocking:
        return check(
            name,
            True,
            f"{len(conflicts)} already in Main; the merge will skip them",
            [item.display_name for item in conflicts[:5]],
            count=len(conflicts),
            auto_skippable=len(conflicts),
        )
    return check(
        name,
        not conflicts,
        passed_detail if not conflicts else f"{len(conflicts)} {failed_detail}",
        [item.display_name for item in conflicts[:5]],
        count=len(conflicts),
        auto_skippable=sum(1 for item in conflicts if item.reason in AUTO_SKIPPABLE) or None,
    )


def check(
    name: str,
    passed: bool,
    detail: str,
    examples: list[str] | None = None,
    *,
    count: int | None = None,
    auto_skippable: int | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "status": "passed" if passed else "failed",
        "detail": detail,
    }
    if examples:
        payload["examples"] = examples[:5]
    if count is not None:
        payload["count"] = count
    if auto_skippable is not None:
        payload["auto_skippable"] = auto_skippable
    return payload


__all__ = [
    "already_absent_graph_deletions",
    "check",
    "committed_tables",
    "conflict_check",
    "count_examples",
    "relationship_conflicts",
]
