"""Promote lineage and provenance for one committed project-branch tree."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import and_, or_, update
from sqlalchemy.orm import aliased
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.assets.edge_corrections import AssetEdgeCorrection
from backend.models.assets.edges import AssetEdge
from backend.models.assets.provenance_operations import (
    ORIGIN_DETERMINISTIC_SYSTEM,
    AssetUnitProvenance,
    ProvenanceOperation,
)
from backend.models.project_branches import (
    ProjectBranch,
    ProjectBranchCommit,
    ProjectBranchMergeRun,
)
from backend.modules.project_branches.branch_runs import requested_via_audit
from backend.modules.project_branches.merge_entries import BranchCommitEntryView
from backend.modules.provenance.mutation_gateway import bind_provenance_operation_context

_PER_ROW_AUDITED_ELSEWHERE = frozenset({"entity", "relationship"})


def bind_branch_merge_write_provenance(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit: ProjectBranchCommit,
    resource_kind: str,
    resource_id: uuid.UUID,
) -> ProvenanceOperation:
    """Create and bind the Main-side audit row before promotion writes.

    Protected assets reject material updates unless the current transaction is
    already bound to a matching provenance operation. Branch promotion used to
    create that operation after ``promote_change``; app-workspace merges
    therefore failed at the database trigger before lineage could be recorded.
    """

    operation = ProvenanceOperation(
        tenant_id=branch.tenant_id,
        project_id=branch.project_id,
        asset_kind=resource_kind,
        asset_id=resource_id,
        operation_type="branch_merge",
        origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
        emitter_kind="system",
        actor_user_id=run.requested_by,
        run_id=run.id,
        source_refs=[
            {
                "kind": "project_branch",
                "id": str(branch.id),
                "commit_id": str(commit.id),
            }
        ],
        metadata_json={
            "branch_name": branch.name,
            "branch_branch_id": str(branch.id),
            "branch_commit_id": str(commit.id),
            "full_trace_retained": True,
            **requested_via_audit(run),
        },
        project_branch_id=None,
    )
    session.add(operation)
    session.flush()
    bind_provenance_operation_context(session, operation.id)
    return operation


def bind_branch_merge_change_provenance(
    session: Session,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit: ProjectBranchCommit,
    change: BranchCommitEntryView,
) -> tuple[str, uuid.UUID]:
    """Bind the audit operation for one committed resource promotion."""

    target = (change.resource_kind, change.logical_resource_id)
    bind_branch_merge_write_provenance(
        session,
        branch=branch,
        run=run,
        commit=commit,
        resource_kind=target[0],
        resource_id=target[1],
    )
    return target


def promote_accepted_provenance(
    session: Session,
    *,
    branch: ProjectBranch,
    run: ProjectBranchMergeRun,
    commit: ProjectBranchCommit,
    accepted: set[tuple[str, uuid.UUID]],
    precreated_operations: set[tuple[str, uuid.UUID]],
    resource_exists_on_main: Callable[[Session, str, uuid.UUID], bool],
) -> dict[str, Any]:
    if not accepted:
        return {
            "lineage_edges": 0,
            "current_units": 0,
            "source_operations": 0,
            "merge_operations": 0,
        }
    accepted_by_kind: dict[str, set[uuid.UUID]] = {}
    for kind, asset_id in accepted:
        accepted_by_kind.setdefault(kind, set()).add(asset_id)
    accepted_target_predicate = or_(
        *(
            and_(
                col(AssetEdge.downstream_kind) == kind,
                col(AssetEdge.downstream_id).in_(asset_ids),
            )
            for kind, asset_ids in accepted_by_kind.items()
        )
    )
    promoted_edges: dict[uuid.UUID, uuid.UUID] = {}
    edges = list(
        session.exec(
            select(AssetEdge)
            .where(AssetEdge.project_branch_id == branch.id)
            .where(accepted_target_predicate)
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    for edge in edges:
        downstream = (edge.downstream_kind, edge.downstream_id)
        upstream = (edge.upstream_kind, edge.upstream_id)
        if downstream not in accepted:
            continue
        if upstream not in accepted and not resource_exists_on_main(
            session, edge.upstream_kind, edge.upstream_id
        ):
            continue
        # The locators are compared with the branch row's stored values, in SQL:
        # the key is NULLS NOT DISTINCT, and a locator may be SQL NULL or JSON
        # null, which Python reads alike and ``= NULL`` never matches.
        stored = aliased(AssetEdge)
        existing = session.exec(
            select(AssetEdge)
            .join(stored, col(stored.id) == edge.id)
            .where(
                col(AssetEdge.locator).is_not_distinct_from(col(stored.locator)),
                col(AssetEdge.downstream_locator).is_not_distinct_from(
                    col(stored.downstream_locator)
                ),
                AssetEdge.tenant_id == edge.tenant_id,
                main_owned_clause(AssetEdge),
                # A layered merge's own edges are already Main; not their own twin.
                col(AssetEdge.project_branch_id).is_distinct_from(branch.id),
                AssetEdge.upstream_kind == edge.upstream_kind,
                AssetEdge.upstream_id == edge.upstream_id,
                AssetEdge.downstream_kind == edge.downstream_kind,
                AssetEdge.downstream_id == edge.downstream_id,
                AssetEdge.edge_type == edge.edge_type,
            )
            .execution_options(include_all_project_branches=True)
        ).first()
        if existing is None:
            edge.project_branch_id = None
            session.add(edge)
            promoted_edges[edge.id] = edge.id
        else:
            promoted_edges[edge.id] = existing.id

    for source_edge_id, target_edge_id in promoted_edges.items():
        corrections = list(
            session.exec(
                select(AssetEdgeCorrection)
                .where(AssetEdgeCorrection.edge_id == source_edge_id)
                .execution_options(include_all_project_branches=True)
            ).all()
        )
        for correction in corrections:
            correction.edge_id = target_edge_id
            correction.project_branch_id = None
            session.add(correction)
        if source_edge_id != target_edge_id:
            session.exec(
                update(AssetUnitProvenance)
                .where(col(AssetUnitProvenance.edge_id) == source_edge_id)
                .values(edge_id=target_edge_id)
            )
            duplicate = session.get(AssetEdge, source_edge_id)
            if duplicate is not None:
                session.delete(duplicate)
    session.flush()

    units = list(
        session.exec(
            select(AssetUnitProvenance)
            .where(AssetUnitProvenance.project_branch_id == branch.id)
            .where(
                or_(
                    *(
                        and_(
                            col(AssetUnitProvenance.asset_kind) == kind,
                            col(AssetUnitProvenance.asset_id).in_(asset_ids),
                        )
                        for kind, asset_ids in accepted_by_kind.items()
                    )
                )
            )
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    accepted_units = units
    operation_ids = {unit.operation_id for unit in accepted_units}
    for unit in accepted_units:
        existing_unit = session.exec(
            select(AssetUnitProvenance)
            .where(
                AssetUnitProvenance.tenant_id == unit.tenant_id,
                main_owned_clause(AssetUnitProvenance),
                col(AssetUnitProvenance.project_branch_id).is_distinct_from(branch.id),
                AssetUnitProvenance.asset_kind == unit.asset_kind,
                AssetUnitProvenance.asset_id == unit.asset_id,
                AssetUnitProvenance.unit_key == unit.unit_key,
            )
            .execution_options(include_all_project_branches=True)
        ).first()
        if existing_unit is not None:
            session.delete(existing_unit)
            session.flush()
        unit.project_branch_id = None
        session.add(unit)
    if operation_ids:
        operations = list(
            session.exec(
                select(ProvenanceOperation)
                .where(col(ProvenanceOperation.id).in_(operation_ids))
                .execution_options(include_all_project_branches=True)
            ).all()
        )
        for operation in operations:
            operation.project_branch_id = None
            session.add(operation)

    merge_operations = 0
    for asset_kind, asset_id in accepted:
        if asset_kind in _PER_ROW_AUDITED_ELSEWHERE:
            # Graph edits carry per-change provenance written in bulk by the
            # flip, and branch-created graph rows one manifest operation.
            continue
        # The merge is audited as a ``branch_merge`` provenance operation, not
        # as a materialization: it produces no content, and a materialization
        # event would make the merge time the asset's "last materialized"
        # and its freshness. The asset's real events move to Main in the flip
        # (``merge_materializations.promote_materialization_history``).
        if (asset_kind, asset_id) not in precreated_operations:
            bind_branch_merge_write_provenance(
                session,
                branch=branch,
                run=run,
                commit=commit,
                resource_kind=asset_kind,
                resource_id=asset_id,
            )
        merge_operations += 1
    return {
        "lineage_edges": len(promoted_edges),
        "current_units": len(accepted_units),
        "source_operations": len(operation_ids),
        "merge_operations": merge_operations,
    }


__all__ = [
    "bind_branch_merge_change_provenance",
    "bind_branch_merge_write_provenance",
    "promote_accepted_provenance",
]
