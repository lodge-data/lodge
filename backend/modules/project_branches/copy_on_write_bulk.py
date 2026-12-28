"""Bounded copy-on-write helpers for branch cleanup and bulk mutations."""

from __future__ import annotations

import copy
import uuid
from collections.abc import Callable, Sequence
from typing import Any, cast

from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_fingerprint import (
    IDENTITY_COLUMNS,
    fork_point_details,
)
from backend.core.ontology.branch_scope import current_project_branch_id, remember_branch_change
from backend.core.ontology.branch_visibility import is_main_owned, is_owned_by, main_owned_clause
from backend.models.project_branches import ProjectBranchChange
from backend.modules.project_branches.branches import record_branch_changes_bulk


def ensure_working_copies(
    session: Session,
    rows: Sequence[Any],
    *,
    resource_kind: str,
    display_name: Callable[[Any], str],
) -> list[Any]:
    """Batch the read, lock, copy, and branch-ledger path for many rows."""

    branch_id = current_project_branch_id()
    if branch_id is None or not rows:
        return list(rows)
    if any(row.project_branch_id not in {None, branch_id} for row in rows):
        raise ValueError("resource belongs to another project branch")
    result_by_logical_id = {row.id: row for row in rows if is_owned_by(row, branch_id)}
    main_by_id = {row.id: row for row in rows if is_main_owned(row)}
    changes = session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch_id)
        .where(ProjectBranchChange.resource_kind == resource_kind)
        .where(col(ProjectBranchChange.logical_resource_id).in_(main_by_id))
        .execution_options(include_all_project_branches=True)
    ).all()
    active_changes = [change for change in changes if change.change_type != "deleted"]
    if active_changes:
        model = type(rows[0])
        logical_by_resource = {
            change.resource_id: change.logical_resource_id for change in active_changes
        }
        working_rows = session.exec(
            select(model)
            .where(col(model.id).in_(logical_by_resource))
            .where(col(model.project_branch_id) == branch_id)
            .execution_options(include_all_project_branches=True)
        ).all()
        result_by_logical_id.update(
            {
                logical_by_resource[working.id]: working
                for working in working_rows
                if working.id in logical_by_resource
            }
        )
    missing_ids = (
        set(main_by_id)
        - set(result_by_logical_id)
        - {change.logical_resource_id for change in changes if change.change_type == "deleted"}
    )
    model = type(rows[0])
    locked_main = (
        session.exec(
            select(model)
            .where(col(model.id).in_(missing_ids))
            .where(main_owned_clause(model))
            .with_for_update(key_share=True)
            .execution_options(include_all_project_branches=True)
        ).all()
        if missing_ids
        else []
    )
    if len(locked_main) != len(missing_ids) or any(
        getattr(row, "archived_at", None) is not None for row in locked_main
    ):
        raise ValueError("Main resource changed before branch working copies were created")
    created: list[tuple[Any, Any]] = []
    for main in locked_main:
        values = {
            column.key: copy.deepcopy(getattr(main, column.key))
            for column in main.__table__.columns
            if column.key not in IDENTITY_COLUMNS
        }
        working = model(**values, project_branch_id=branch_id)
        session.add(working)
        created.append((main, working))
    if created:
        # The branch write guard runs during this flush. Reserve these rows for
        # the bulk ledger write first, otherwise its after-flush hook emits one
        # ProjectBranchChange upsert per working copy and the batched write
        # below merely repeats that work.
        for _, working in created:
            remember_branch_change(session, resource_kind, working.id)
        session.flush()
        record_branch_changes_bulk(
            session,
            project_id=created[0][0].project_id,
            tenant_id=getattr(created[0][0], "tenant_id", None),
            rows=[
                {
                    "resource_kind": resource_kind,
                    "resource_id": working.id,
                    "logical_resource_id": main.id,
                    "display_name": display_name(main),
                    "change_type": "updated",
                    "details": fork_point_details(main),
                }
                for main, working in created
            ],
        )
        if resource_kind == "entity":
            _clone_geo_positions(session, created=created, branch_id=branch_id)
        result_by_logical_id.update({main.id: working for main, working in created})
    if len(result_by_logical_id) != len(rows):
        raise ValueError("a branch resource was deleted while working copies were created")
    return [result_by_logical_id[row.id] for row in rows]


def visible_rows_for_kind(
    session: Session,
    model: Any,
    row_ids: Sequence[uuid.UUID],
    *,
    resource_kind: str,
) -> dict[uuid.UUID, Any]:
    """Resolve many logical ids through the current branch overlay."""

    requested_ids = set(row_ids)
    if not requested_ids:
        return {}
    branch_id = current_project_branch_id()
    if branch_id is None:
        return {
            row.id: row
            for row in session.exec(
                select(model)
                .where(col(model.id).in_(requested_ids))
                .where(main_owned_clause(model))
            ).all()
        }
    changes = session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch_id)
        .where(ProjectBranchChange.resource_kind == resource_kind)
        .where(
            or_(
                col(ProjectBranchChange.logical_resource_id).in_(requested_ids),
                col(ProjectBranchChange.resource_id).in_(requested_ids),
            )
        )
        .execution_options(include_all_project_branches=True)
    ).all()
    change_by_requested_id = {
        requested_id: change
        for change in changes
        for requested_id in (change.logical_resource_id, change.resource_id)
        if requested_id in requested_ids
    }
    visible_changes = {
        requested_id: change
        for requested_id, change in change_by_requested_id.items()
        if change.change_type != "deleted"
    }
    rows_by_requested_id: dict[uuid.UUID, Any] = {}
    if visible_changes:
        requested_ids_by_resource_id: dict[uuid.UUID, list[uuid.UUID]] = {}
        for requested_id, change in visible_changes.items():
            requested_ids_by_resource_id.setdefault(change.resource_id, []).append(requested_id)
        branch_rows = session.exec(
            select(model)
            .where(col(model.id).in_(requested_ids_by_resource_id))
            .where(col(model.project_branch_id) == branch_id)
            .execution_options(include_all_project_branches=True)
        ).all()
        for row in branch_rows:
            for requested_id in requested_ids_by_resource_id.get(row.id, []):
                rows_by_requested_id[requested_id] = row
    inherited_ids = requested_ids - set(change_by_requested_id)
    if inherited_ids:
        rows_by_requested_id.update(
            {
                row.id: row
                for row in session.exec(
                    select(model)
                    .where(col(model.id).in_(inherited_ids))
                    .where(main_owned_clause(model))
                    .execution_options(include_all_project_branches=True)
                ).all()
            }
        )
    return rows_by_requested_id


def _clone_geo_positions(
    session: Session,
    *,
    created: Sequence[tuple[Any, Any]],
    branch_id: uuid.UUID,
) -> None:
    from backend.models.knowledge.entity_geo_positions import EntityGeoPosition

    working_id_by_logical_id = {main.id: working.id for main, working in created}
    positions = session.exec(
        select(EntityGeoPosition)
        .where(col(EntityGeoPosition.entity_id).in_(working_id_by_logical_id))
        .where(main_owned_clause(EntityGeoPosition))
        .execution_options(include_all_project_branches=True)
    ).all()
    for position in positions:
        values = {
            column.key: copy.deepcopy(getattr(position, column.key))
            for column in cast(Any, EntityGeoPosition).__table__.columns
            if column.key not in IDENTITY_COLUMNS and column.key != "entity_id"
        }
        session.add(
            EntityGeoPosition(
                **values,
                entity_id=working_id_by_logical_id[position.entity_id],
                project_branch_id=branch_id,
            )
        )


__all__ = ["ensure_working_copies", "visible_rows_for_kind"]
