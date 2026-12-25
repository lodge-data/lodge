"""Review checks that must pass before a project branch can merge."""

from __future__ import annotations

from typing import Any

from sqlalchemy import tuple_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.branch_checks_global import (
    archived_check,
    branch_global_checks,
    deletion_check,
    mapping_reference_check,
    open_branch_runs,
    runs_check,
    uncommitted_check,
)
from backend.modules.project_branches.branch_checks_global import check as _check
from backend.modules.project_branches.branch_checks_global import (
    conflict_check as _conflict_check,
)
from backend.modules.project_branches.branch_conflicts import (
    BranchConflict,
    committed_entities_and_relationships,
    divergence_conflicts,
    name_conflicts,
    relationship_conflicts,
    table_conflicts,
)
from backend.modules.project_branches.branch_resource_integrity import (
    NAME_UNIQUE_MODELS,
    NAMED_MODELS,
    missing_committed_resource_names,
)
from backend.modules.project_branches.branches import latest_branch_commit
from backend.modules.project_branches.copy_on_write import logical_resource_ids_for_branch
from backend.modules.project_branches.relationship_evidence import relationships_without_evidence
from backend.modules.project_branches.type_content_integrity import changed_type_names


def branch_checks_in_scope(
    session: Session,
    branch: ProjectBranch,
    *,
    checkpoint: Any = None,
    publish_progress: Any = None,
    include_absent_deletion_conflicts: bool = True,
) -> tuple[dict[str, Any], list[BranchConflict]]:
    commit = latest_branch_commit(session, branch)
    if commit is not None:
        from backend.modules.project_branches.branch_checks_bulk_graph import (
            bulk_graph_branch_checks,
            should_use_bulk_graph_checks,
        )

        if should_use_bulk_graph_checks(session, commit=commit):
            return bulk_graph_branch_checks(
                session,
                branch=branch,
                commit=commit,
                open_runs=open_branch_runs(session),
                include_absent_deletion_conflicts=include_absent_deletion_conflicts,
            )
    from backend.modules.project_branches.branch_check_batches import check_commit_batches

    return check_commit_batches(
        session,
        branch,
        commit,
        _regular_checks_for_entries,
        checkpoint=checkpoint,
        publish_progress=publish_progress,
    )


def _regular_checks_for_entries(
    session: Session,
    branch: ProjectBranch,
    commit: Any,
    committed: list[Any],
    *,
    include_global_checks: bool,
) -> tuple[dict[str, Any], list[BranchConflict]]:
    committed_keys = [(entry.resource_kind, entry.resource_id) for entry in committed]
    committed_changes = (
        list(
            session.exec(
                select(
                    ProjectBranchChange.resource_kind,
                    ProjectBranchChange.resource_id,
                    ProjectBranchChange.after_fingerprint,
                ).where(
                    ProjectBranchChange.branch_id == branch.id,
                    tuple_(
                        col(ProjectBranchChange.resource_kind),
                        col(ProjectBranchChange.resource_id),
                    ).in_(committed_keys),
                )
            ).all()
        )
        if committed_keys
        else []
    )
    changes_by_resource = {
        (kind, resource_id): fingerprint for kind, resource_id, fingerprint in committed_changes
    }
    stale_commit_entries = [
        entry.display_name
        for entry in committed
        if (changes_by_resource.get((entry.resource_kind, entry.resource_id)) != entry.fingerprint)
    ]
    checks: list[dict[str, Any]] = [
        _check(
            "committed_changes",
            bool(committed),
            (
                f"{len(committed)} committed change{'s' if len(committed) != 1 else ''}"
                if committed
                else "No committed changes"
            ),
        ),
        _check(
            "commit_matches_worktree",
            not stale_commit_entries,
            (
                "Committed resources match the branch worktree"
                if not stale_commit_entries
                else f"{len(stale_commit_entries)} committed resource(s) changed after commit"
            ),
            examples=stale_commit_entries[:5],
            count=len(stale_commit_entries),
        ),
    ]
    changed_types = changed_type_names(session, branch, committed)
    checks.append(
        _check(
            "schema_type_content",
            not changed_types,
            "Committed type definitions match their current content"
            if not changed_types
            else f"{len(changed_types)} type definition(s) need review and recommit",
            examples=changed_types[:5],
            count=len(changed_types),
        )
    )
    missing_committed_resources = missing_committed_resource_names(
        session,
        branch,
        committed,
    )
    checks.append(
        _check(
            "committed_resources_present",
            not missing_committed_resources,
            (
                "Every committed live resource still exists in the branch"
                if not missing_committed_resources
                else (
                    f"{len(missing_committed_resources)} committed resource(s) no longer "
                    "exist in the branch; revert or recommit those changes"
                )
            ),
            examples=missing_committed_resources[:5],
            count=len(missing_committed_resources),
        )
    )
    global_checks = branch_global_checks(session, branch, commit) if include_global_checks else None
    checks.append(global_checks["all_changes_committed"] if global_checks else uncommitted_check(0))
    checks.append(
        global_checks["entity_delete_dependencies"] if global_checks else deletion_check(0, [])
    )
    checks.append(
        global_checks["mapping_reference_dependencies"]
        if global_checks
        else mapping_reference_check(0, [])
    )
    checks.append(
        global_checks["archived_entity_overlays"] if global_checks else archived_check(0, [])
    )
    divergences = divergence_conflicts(session, branch, committed, NAMED_MODELS)
    checks.append(
        _conflict_check(
            "main_has_not_diverged",
            divergences,
            passed_detail="Main still matches every edited resource's branch point",
            failed_detail="Main resource(s) changed after checkout",
        )
    )

    checks.append(global_checks["runs_settled"] if global_checks else runs_check([]))

    # Tombstones still require worktree, base, and dependency checks above,
    # but do not promote live content or claim a name in Main.
    live_committed = [entry for entry in committed if entry.change_type != "deleted"]
    entities, relationships = committed_entities_and_relationships(session, live_committed)
    committed_entity_ids = {entity.id for entity in entities}
    missing_evidence = [
        entity.canonical_name
        for entity in entities
        if not (
            entity.source_asset_id
            or entity.source_mapping_id
            or entity.source_locator
            or entity.source_documents
        )
    ]
    checks.append(
        _check(
            "entity_provenance",
            not missing_evidence,
            "Every committed entity retains source evidence"
            if not missing_evidence
            else f"{len(missing_evidence)} committed entity record(s) lack source evidence",
            examples=missing_evidence[:5],
            count=len(missing_evidence),
        )
    )

    endpoint_ids = {
        endpoint_id
        for relationship in relationships
        for endpoint_id in (relationship.from_entity_id, relationship.to_entity_id)
    }
    logical_endpoint_ids = logical_resource_ids_for_branch(
        session,
        branch_id=branch.id,
        project_id=branch.project_id,
        resource_kind="entity",
        resource_ids=endpoint_ids,
    )
    from backend.modules.project_branches.branch_check_batches import committed_endpoint_ids

    committed_or_main_entity_ids = (
        committed_endpoint_ids(session, branch, commit, endpoint_ids) | committed_entity_ids
    )
    if endpoint_ids:
        candidate_main_ids = endpoint_ids | set(logical_endpoint_ids.values())
        committed_or_main_entity_ids.update(
            session.exec(
                select(Entity.id)
                .where(
                    col(Entity.id).in_(candidate_main_ids),
                    Entity.project_id == branch.project_id,
                    main_owned_clause(Entity),
                )
                .execution_options(include_all_project_branches=True)
            ).all()
        )
    invalid_relationships = [
        str(relationship.id)
        for relationship in relationships
        if any(
            endpoint_id not in committed_or_main_entity_ids
            and logical_endpoint_ids.get(endpoint_id) not in committed_or_main_entity_ids
            for endpoint_id, owner_project_id in (
                (relationship.from_entity_id, relationship.from_entity_project_id),
                (relationship.to_entity_id, relationship.to_entity_project_id),
            )
            if owner_project_id is None
        )
    ]
    checks.append(
        _check(
            "relationship_endpoints",
            not invalid_relationships,
            "Every committed relationship resolves to committed or Main entities"
            if not invalid_relationships
            else (
                f"{len(invalid_relationships)} committed relationship(s) point to "
                "uncommitted branch entities"
            ),
            examples=invalid_relationships[:5],
            count=len(invalid_relationships),
        )
    )
    missing_evidence = relationships_without_evidence(session, relationships)
    checks.append(
        _check(
            "relationship_provenance",
            not missing_evidence,
            "Every committed relationship retains source evidence"
            if not missing_evidence
            else (f"{len(missing_evidence)} committed relationship record(s) lack source evidence"),
            examples=missing_evidence[:5],
            count=len(missing_evidence),
        )
    )
    duplicate_relationships = relationship_conflicts(session, branch, relationships)
    checks.append(
        _conflict_check(
            "relationship_live_conflicts",
            duplicate_relationships,
            passed_detail="No committed relationship duplicates a Main fact",
            failed_detail="relationship(s) already exist in Main",
        )
    )

    committed_table_ids = {
        change.resource_id for change in live_committed if change.resource_kind == "datatable"
    }
    committed_tables = (
        list(
            session.exec(select(DataTable).where(col(DataTable.id).in_(committed_table_ids))).all()
        )
        if committed_table_ids
        else []
    )
    empty_tables = [
        table.display_name
        for table in committed_tables
        if table.row_count <= 0 or not table.columns
    ]
    checks.append(
        _check(
            "structured_outputs",
            not empty_tables,
            "Committed tables contain rows and a schema"
            if not empty_tables
            else f"{len(empty_tables)} committed table(s) are empty or schemaless",
            examples=empty_tables[:5],
            count=len(empty_tables),
        )
    )
    tables_without_evidence = [
        table.display_name
        for table in committed_tables
        if not (
            table.source_filename
            or table.source_path
            or table.connector_config_id
            or table.document_id
            or table.content_hash
            or table.live_transaction_id
        )
    ]
    checks.append(
        _check(
            "table_provenance",
            not tables_without_evidence,
            "Every committed table retains source lineage"
            if not tables_without_evidence
            else f"{len(tables_without_evidence)} committed table(s) lack source lineage",
            examples=tables_without_evidence[:5],
            count=len(tables_without_evidence),
        )
    )
    duplicate_tables = table_conflicts(session, branch, committed_tables)
    checks.append(
        _conflict_check(
            "table_live_conflicts",
            duplicate_tables,
            passed_detail="No committed table duplicates a Main dataset",
            failed_detail="table(s) duplicate Main content",
        )
    )

    taken_names = name_conflicts(session, branch, live_committed, NAME_UNIQUE_MODELS)
    checks.append(
        _conflict_check(
            "no_live_name_conflicts",
            taken_names,
            passed_detail="No Main resource names conflict",
            failed_detail="Main name conflict(s) need a rename or a drop",
        )
    )
    conflicts = [*divergences, *duplicate_relationships, *duplicate_tables, *taken_names]
    return {"checks": checks}, conflicts


__all__ = ["branch_checks_in_scope"]
