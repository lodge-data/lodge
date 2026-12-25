"""Database worksets and lossless audit manifests for already-absent graph deletes."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.project_branches import ProjectBranch, ProjectBranchCommit
from backend.modules.project_branches.commit_tree import tree_sql


def prepare_absent_graph_deletions(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
) -> dict[str, Any]:
    """Freeze no-op decisions without creating a Python object for every tombstone.

    The immutable commit stores the full input. The audit stores the complement
    of this workset: every stable graph tombstone except the listed entry IDs
    was already absent. That is an exact set, not a capped preview, and remains
    reconstructible after Main changes or this transaction's temp table drops.
    """

    if (
        commit.branch_id != branch.id
        or commit.project_id != branch.project_id
        or commit.tenant_id != branch.tenant_id
    ):
        raise ValueError("graph deletion manifest must belong to the merge branch")
    # Tombstones are per-change entries, so the per-change partial indexes
    # hold all of them. One arm per kind: each NOT EXISTS then stands alone
    # and plans as an anti join, not as a probe per entry under an OR.
    tombstone = "resource_id = logical_resource_id AND change_type = 'deleted'"
    params: dict[str, Any] = {
        "project": branch.project_id,
        "branch": branch.id,
        "tenant": branch.tenant_id,
    }
    arms = []
    for kind, table in (("entity", "entities"), ("relationship", "entity_relationships")):
        tree, tree_params = tree_sql(
            commit,
            prefix=f"tree_{kind}",
            per_change_only=True,
            where=text(f"{tombstone} AND resource_kind = '{kind}'"),
        )
        params.update(tree_params)
        arms.append(
            f"SELECT entry.id FROM {tree} AS entry "
            "WHERE entry.project_id=:project AND entry.branch_id=:branch "
            "AND entry.tenant_id IS NOT DISTINCT FROM :tenant "
            f"AND NOT EXISTS (SELECT 1 FROM {table} AS main "
            "WHERE main.id=entry.logical_resource_id AND main.project_id=:project "
            f"AND {main_owned_sql('main', table=table)})"
        )
    session.execute(text("DROP TABLE IF EXISTS pg_temp._branch_merge_absent_deletions"))
    session.execute(
        text(
            "CREATE TEMP TABLE _branch_merge_absent_deletions ON COMMIT DROP AS "
            + " UNION ALL ".join(arms)
        ),
        params,
    )
    session.execute(text("CREATE UNIQUE INDEX ON pg_temp._branch_merge_absent_deletions (id)"))
    session.execute(text("ANALYZE pg_temp._branch_merge_absent_deletions"))
    count = session.scalar(text("SELECT count(*) FROM pg_temp._branch_merge_absent_deletions"))
    if not count:
        return {"count": 0}
    tree, tree_params = tree_sql(
        commit,
        per_change_only=True,
        where=text(f"{tombstone} AND resource_kind IN ('entity', 'relationship')"),
    )
    exceptions = session.execute(
        text(f"""
        SELECT entry.id FROM {tree} AS entry
        WHERE entry.project_id=:project AND entry.branch_id=:branch
          AND entry.tenant_id IS NOT DISTINCT FROM :tenant
          AND NOT EXISTS (
            SELECT 1 FROM pg_temp._branch_merge_absent_deletions AS absent WHERE absent.id=entry.id
          )
        ORDER BY entry.id
    """),
        {**params, **tree_params},
    ).scalars()
    return {
        "count": int(count),
        "commit_id": str(commit.id),
        "selection": "stable_graph_tombstones_except_entry_ids",
        "except_entry_ids": [str(entry_id) for entry_id in exceptions],
    }


__all__ = ["prepare_absent_graph_deletions"]
