"""Set-based merge readiness checks for graph-heavy branch commits."""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import aliased
from sqlmodel import Session, col, select

from backend.core.db.row_security_joins import row_security_from
from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchCommitEntry,
)
from backend.modules.project_branches.branch_checks_bulk_support import (
    already_absent_graph_deletions as _already_absent_graph_deletions,
)
from backend.modules.project_branches.branch_checks_bulk_support import (
    check as _check,
)
from backend.modules.project_branches.branch_checks_bulk_support import (
    committed_tables as _committed_tables,
)
from backend.modules.project_branches.branch_checks_bulk_support import (
    conflict_check as _conflict_check,
)
from backend.modules.project_branches.branch_checks_bulk_support import (
    count_examples as _count_examples,
)
from backend.modules.project_branches.branch_checks_bulk_support import (
    relationship_conflicts as _relationship_conflicts,
)
from backend.modules.project_branches.branch_checks_global import (
    mapping_reference_check,
    uncommitted_check,
)
from backend.modules.project_branches.branch_checks_mapping_references import (
    mapping_reference_dependencies,
)
from backend.modules.project_branches.branch_conflicts import (
    BranchConflict,
    divergence_conflicts,
    name_conflicts,
    table_conflicts,
)
from backend.modules.project_branches.branch_resource_integrity import (
    NAME_UNIQUE_MODELS,
    NAMED_MODELS,
    missing_committed_resource_names,
)
from backend.modules.project_branches.commit_tree import (
    commit_entry_counts,
    tree_sql,
    tree_subquery,
)
from backend.modules.project_branches.relationship_evidence import CONTRIBUTION_EVIDENCE_SQL
from backend.modules.project_branches.stage_state import (
    load_stage_state,
    staged_sql,
)
from backend.modules.project_branches.type_content_integrity import changed_type_names

_MAX_NON_GRAPH_ENTRIES = 5_000
_MAIN_ENTITY = main_owned_sql("main_entity", table="entities")
_MAIN_RELATIONSHIP = main_owned_sql("main_relationship", table="entity_relationships")


def should_use_bulk_graph_checks(
    session: Session,
    *,
    commit: ProjectBranchCommit,
) -> bool:
    tree, params = tree_sql(commit)
    row = session.execute(
        text(
            f"""
            SELECT
                count(*) FILTER (
                    WHERE resource_kind IN ('entity', 'relationship')
                ) AS graph_count,
                count(*) FILTER (
                    WHERE resource_kind IN ('entity', 'relationship')
                      AND NOT (
                          resource_id = logical_resource_id
                          AND (
                              change_type IN ('created', 'updated')
                              OR (
                                  change_type = 'deleted'
                                  AND (
                                      resource_kind = 'entity'
                                      AND NOT EXISTS (
                                          SELECT 1 FROM entities AS main_entity
                                           WHERE main_entity.id = logical_resource_id
                                             AND main_entity.project_id = entry.project_id
                                             AND {_MAIN_ENTITY}
                                      )
                                      OR resource_kind = 'relationship'
                                      AND NOT EXISTS (
                                          SELECT 1
                                            FROM entity_relationships AS main_relationship
                                           WHERE main_relationship.id = logical_resource_id
                                             AND main_relationship.project_id = entry.project_id
                                             AND {_MAIN_RELATIONSHIP}
                                      )
                                  )
                              )
                          )
                      )
                ) AS unsafe_graph_count,
                count(*) FILTER (
                    WHERE resource_kind NOT IN ('entity', 'relationship')
                ) AS other_count
            FROM {tree} AS entry
            """
        ),
        params,
    ).one()
    # The regular path performs a name lookup per graph entry. Even a 1,000-row
    # branch therefore paid 1,021 readiness queries, while this set-based path
    # used 26. Its fixed cost is small enough for a single safe graph entry, so
    # cardinality is not a reason to retain the N+1 path.
    return (
        int(row.graph_count or 0) > 0
        and int(row.unsafe_graph_count or 0) == 0
        and int(row.other_count or 0) <= _MAX_NON_GRAPH_ENTRIES
    )


def bulk_graph_branch_checks(
    session: Session,
    *,
    branch: ProjectBranch,
    commit: ProjectBranchCommit,
    open_runs: list[tuple[str, Any]],
    include_absent_deletion_conflicts: bool = True,
) -> tuple[dict[str, Any], list[BranchConflict]]:
    """Return the regular verdict without hydrating the graph-sized ledger."""

    staged = staged_sql("change", load_stage_state(session, branch.id))
    counts = session.execute(
        text(
            f"""
            SELECT
                count(*) AS total,
                count(*) FILTER (WHERE {staged}) AS staged_count,
                count(*) FILTER (
                    WHERE change.committed_fingerprint IS NULL AND NOT {staged}
                ) AS untracked,
                count(*) FILTER (
                    WHERE change.committed_fingerprint IS NOT NULL
                      AND change.after_fingerprint IS DISTINCT FROM change.committed_fingerprint
                      AND NOT {staged}
                ) AS modified,
                count(*) FILTER (
                    WHERE change.after_fingerprint IS NOT NULL
                      AND change.after_fingerprint IS DISTINCT FROM change.committed_fingerprint
                ) AS uncommitted
            FROM project_branch_changes AS change
            WHERE change.branch_id = :branch_id
            """
        ),
        {"branch_id": branch.id},
    ).one()
    committed_count = commit_entry_counts(session, [commit])[commit.id]
    tree, params = tree_sql(commit)
    stale_count, stale_examples = _count_examples(
        session,
        f"""
        SELECT entry.display_name
        FROM {tree} AS entry
        LEFT JOIN project_branch_changes AS change
          ON change.branch_id = entry.branch_id
         AND change.resource_kind = entry.resource_kind
         AND change.resource_id = entry.resource_id
        WHERE change.id IS NULL
           OR change.after_fingerprint IS DISTINCT FROM entry.fingerprint
        """,
        params,
    )
    missing_graph_count, missing_graph_examples = _count_examples(
        session,
        f"""
        SELECT entry.resource_kind || ': ' || entry.display_name
        FROM {tree} AS entry
        LEFT JOIN entities AS entity
          ON entry.resource_kind = 'entity'
         AND entity.id = entry.resource_id
         AND entity.project_branch_id = entry.branch_id
        LEFT JOIN entity_relationships AS relationship
          ON entry.resource_kind = 'relationship'
         AND relationship.id = entry.resource_id
         AND relationship.project_branch_id = entry.branch_id
        WHERE entry.resource_kind IN ('entity', 'relationship')
          AND entry.change_type <> 'deleted'
          AND entity.id IS NULL
          AND relationship.id IS NULL
        """,
        params,
    )
    tree_rows = tree_subquery(commit, name="entry")
    entry = aliased(ProjectBranchCommitEntry, tree_rows)
    non_graph_entries = list(
        session.exec(
            select(entry).where(col(entry.resource_kind).notin_({"entity", "relationship"}))
        ).all()
    )
    missing_other = missing_committed_resource_names(session, branch, non_graph_entries)
    changed_types = changed_type_names(session, branch, non_graph_entries)
    archived_count, archived_examples = _count_examples(
        session,
        """
        SELECT entity.canonical_name
        FROM project_branch_changes AS change
        JOIN entities AS entity
          ON entity.id = change.resource_id
         AND entity.project_branch_id = change.branch_id
        WHERE change.branch_id = :branch_id
          AND change.resource_kind = 'entity'
          AND entity.archived_at IS NOT NULL
          AND NOT (
              change.committed_fingerprint IS NOT NULL
              AND change.after_fingerprint IS NOT DISTINCT FROM change.committed_fingerprint
          )
        """,
        {"branch_id": branch.id},
    )
    divergences = divergence_conflicts(session, branch, non_graph_entries, NAMED_MODELS)
    missing_evidence_count, missing_evidence_examples = _count_examples(
        session,
        f"""
        SELECT entity.canonical_name
        FROM {tree} AS entry
        JOIN entities AS entity ON entity.id = entry.resource_id
        WHERE entry.resource_kind = 'entity'
          AND entity.source_asset_id IS NULL
          AND entity.source_mapping_id IS NULL
          AND coalesce(entity.source_locator, '{{}}'::jsonb) = '{{}}'::jsonb
          AND coalesce(cardinality(entity.source_documents), 0) = 0
        """,
        params,
    )
    from_main_entity = row_security_from(
        "entities", "main_entity", "from_copy.logical_resource_id, relationship.from_entity_id"
    )
    to_main_entity = row_security_from(
        "entities", "main_entity", "to_copy.logical_resource_id, relationship.to_entity_id"
    )
    invalid_endpoint_count, invalid_endpoint_examples = _count_examples(
        session,
        f"""
        SELECT relationship.id::text
        FROM {tree} AS entry
        JOIN entity_relationships AS relationship ON relationship.id = entry.resource_id
        LEFT JOIN project_branch_changes AS from_copy
          ON from_copy.branch_id = entry.branch_id
         AND from_copy.project_id = entry.project_id
         AND from_copy.resource_kind = 'entity'
         AND from_copy.resource_id = relationship.from_entity_id
        LEFT JOIN project_branch_changes AS to_copy
          ON to_copy.branch_id = entry.branch_id
         AND to_copy.project_id = entry.project_id
         AND to_copy.resource_kind = 'entity'
         AND to_copy.resource_id = relationship.to_entity_id
        WHERE entry.resource_kind = 'relationship'
          AND (
              (
                  relationship.from_entity_project_id IS NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM {tree} AS entity_entry
                      WHERE entity_entry.resource_kind = 'entity'
                        AND entity_entry.resource_id = relationship.from_entity_id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM {from_main_entity}
                      WHERE main_entity.project_id = :project_id
                        AND {_MAIN_ENTITY}
                  )
              )
              OR
              (
                  relationship.to_entity_project_id IS NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM {tree} AS entity_entry
                      WHERE entity_entry.resource_kind = 'entity'
                        AND entity_entry.resource_id = relationship.to_entity_id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM {to_main_entity}
                      WHERE main_entity.project_id = :project_id
                        AND {_MAIN_ENTITY}
                  )
              )
          )
        """,
        {**params, "project_id": branch.project_id},
    )
    missing_relationship_evidence_count, missing_relationship_evidence_examples = _count_examples(
        session,
        f"""
            SELECT relationship.id::text
            FROM {tree} AS entry
            JOIN entity_relationships AS relationship ON relationship.id = entry.resource_id
            WHERE entry.resource_kind = 'relationship'
              AND relationship.source_chunk_id IS NULL
              AND relationship.source_asset_id IS NULL
              AND relationship.source_materialization_id IS NULL
              AND coalesce(nullif(relationship.source_locator, 'null'::jsonb),
                           '{{}}'::jsonb) = '{{}}'::jsonb
              AND relationship.projection_run_id IS NULL
              AND NOT {CONTRIBUTION_EVIDENCE_SQL}
            """,
        params,
    )
    relationship_conflicts = _relationship_conflicts(session, branch, commit)
    already_absent_graph_deletions = (
        _already_absent_graph_deletions(session, commit)
        if include_absent_deletion_conflicts
        else []
    )
    tables = _committed_tables(session, non_graph_entries)
    empty_tables = [
        table.display_name for table in tables if table.row_count <= 0 or not table.columns
    ]
    tables_without_evidence = [
        table.display_name
        for table in tables
        if not (
            table.source_filename
            or table.source_path
            or table.connector_config_id
            or table.document_id
            or table.content_hash
            or table.live_transaction_id
        )
    ]
    duplicate_tables = table_conflicts(session, branch, tables)
    other_name_conflicts = name_conflicts(session, branch, non_graph_entries, NAME_UNIQUE_MODELS)
    checks = [
        _check("committed_changes", committed_count > 0, f"{committed_count} committed changes"),
        uncommitted_check(int(counts.uncommitted or 0)),
        _check(
            "commit_matches_worktree",
            stale_count == 0,
            "Committed resources match the branch worktree"
            if not stale_count
            else f"{stale_count} committed resource(s) changed after commit",
            stale_examples,
        ),
        _check(
            "schema_type_content",
            not changed_types,
            "Committed type definitions match their current content"
            if not changed_types
            else f"{len(changed_types)} type definition(s) need review and recommit",
            changed_types[:5],
            count=len(changed_types),
        ),
        _check(
            "committed_resources_present",
            missing_graph_count == 0 and not missing_other,
            "Every committed live resource still exists in the branch"
            if not missing_graph_count and not missing_other
            else f"{missing_graph_count + len(missing_other)} committed resource(s) are missing",
            [*missing_graph_examples, *missing_other[:5]][:5],
        ),
        _check(
            "entity_delete_dependencies",
            True,
            "Every deleted entity's Main relationships are committed",
        ),
        mapping_reference_check(*mapping_reference_dependencies(session, branch, commit)),
        _check(
            "archived_entity_overlays",
            archived_count == 0,
            "No unsettled archived entity working copies hide Main"
            if not archived_count
            else f"{archived_count} unsettled archived entity working copies hide Main",
            archived_examples,
        ),
        _conflict_check(
            "main_has_not_diverged",
            divergences,
            "Main still matches every edited resource's branch point",
            "Main resource(s) changed after checkout",
        ),
        _check(
            "runs_settled",
            not open_runs,
            "All branch runs are settled"
            if not open_runs
            else f"{len(open_runs)} branch runtime(s) still active",
            [f"{label}: {row_id}" for label, row_id in open_runs[:5]],
        ),
        _check(
            "entity_provenance",
            missing_evidence_count == 0,
            "Every committed entity retains source evidence"
            if not missing_evidence_count
            else f"{missing_evidence_count} committed entity record(s) lack source evidence",
            missing_evidence_examples,
        ),
        _check(
            "relationship_endpoints",
            invalid_endpoint_count == 0,
            "Every committed relationship resolves to committed or Main entities"
            if not invalid_endpoint_count
            else f"{invalid_endpoint_count} relationship(s) have uncommitted endpoints",
            invalid_endpoint_examples,
        ),
        _check(
            "relationship_provenance",
            missing_relationship_evidence_count == 0,
            "Every committed relationship retains source evidence"
            if not missing_relationship_evidence_count
            else (
                f"{missing_relationship_evidence_count} committed relationship record(s) "
                "lack source evidence"
            ),
            missing_relationship_evidence_examples,
        ),
        _conflict_check(
            "relationship_live_conflicts",
            relationship_conflicts,
            "No committed relationship duplicates a Main fact",
            "relationship(s) already exist in Main",
        ),
        _check(
            "structured_outputs",
            not empty_tables,
            "Committed tables contain rows and a schema"
            if not empty_tables
            else f"{len(empty_tables)} committed table(s) are empty or schemaless",
            empty_tables[:5],
        ),
        _check(
            "table_provenance",
            not tables_without_evidence,
            "Every committed table retains source lineage"
            if not tables_without_evidence
            else f"{len(tables_without_evidence)} committed table(s) lack source lineage",
            tables_without_evidence[:5],
        ),
        _conflict_check(
            "table_live_conflicts",
            duplicate_tables,
            "No committed table duplicates a Main dataset",
            "table(s) duplicate Main content",
        ),
        _conflict_check(
            "no_live_name_conflicts",
            other_name_conflicts,
            "No Main resource names conflict",
            "Main name conflict(s) need a rename or a drop",
        ),
    ]
    conflicts = [
        *divergences,
        *relationship_conflicts,
        *duplicate_tables,
        *other_name_conflicts,
        *already_absent_graph_deletions,
    ]
    return {
        "ready": all(check["status"] == "passed" for check in checks),
        "commit_id": str(commit.id),
        "committed_count": committed_count,
        "staged_count": int(counts.staged_count or 0),
        "untracked_count": int(counts.untracked or 0),
        "modified_count": int(counts.modified or 0),
        "checks": checks,
        "conflict_summary": {
            "total": len(conflicts),
            "auto_skippable": sum(1 for item in conflicts if item.auto_skippable),
            "by_reason": dict(Counter(item.reason for item in conflicts)),
        },
    }, conflicts


__all__ = [
    "bulk_graph_branch_checks",
    "should_use_bulk_graph_checks",
]
