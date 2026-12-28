"""Generic copy-on-write for branch-scoped project resources."""

from __future__ import annotations

import copy
import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import ColumnElement, exists, or_
from sqlalchemy import inspect as sa_inspect
from sqlmodel import Session, col, select

from backend.core.ontology.branch_fingerprint import (
    IDENTITY_COLUMNS,
    fork_point_details,
)
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import (
    is_main_owned,
    is_owned_by,
    main_owned_clause,
    owned_by_clause,
)
from backend.models.project_branches import ProjectBranchChange
from backend.modules.project_branches.branches import record_branch_change


def ensure_working_copy(
    session: Session,
    row: Any,
    *,
    resource_kind: str,
    display_name: str,
    actor_id: uuid.UUID | None = None,
    allow_archived: bool = False,
) -> Any:
    """Return a branch-owned copy while retaining the Main logical identity.

    An archived Main row is refused unless the caller sets ``allow_archived``:
    a re-materialization refreshes merged-away members in place, as Main's own
    run does, and their copies stay archived.
    """

    branch_id = current_project_branch_id()
    if branch_id is None or is_owned_by(row, branch_id):
        return row
    if not is_main_owned(row):
        raise ValueError("resource belongs to another project branch")
    existing = session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch_id)
        .where(ProjectBranchChange.resource_kind == resource_kind)
        .where(ProjectBranchChange.logical_resource_id == row.id)
        .execution_options(include_all_project_branches=True)
    ).first()
    if existing is not None:
        working = session.exec(
            select(type(row))
            .where(col(type(row).id) == existing.resource_id)
            .where(col(type(row).project_branch_id) == branch_id)
            .execution_options(include_all_project_branches=True)
        ).first()
        if working is not None:
            return working

    # Serialize first-copy creation against Main mutations. Stable-identity
    # consolidation locks its asserted cohort; without the matching lock here,
    # a branch could fork a row after the consolidation preflight but before
    # the Main transaction commits, preserving a stale or retired identity.
    # The lock leaves the row's key alone, so a refresh that only links to the
    # record does not hold the copy up.
    locked_main = session.exec(
        select(type(row))
        .where(
            col(type(row).id) == row.id,
            main_owned_clause(type(row)),
        )
        .with_for_update(key_share=True)
        .execution_options(include_all_project_branches=True)
    ).first()
    if locked_main is None or (
        getattr(locked_main, "archived_at", None) is not None and not allow_archived
    ):
        raise ValueError("Main resource changed before the branch working copy was created")
    row = locked_main

    values = {name: copy.deepcopy(getattr(row, name)) for name in copied_attributes(type(row))}
    working = type(row)(**values, project_branch_id=branch_id)
    session.add(working)
    session.flush()
    record_branch_change(
        session,
        project_id=row.project_id,
        tenant_id=getattr(row, "tenant_id", None),
        resource_kind=resource_kind,
        resource_id=working.id,
        logical_resource_id=row.id,
        display_name=display_name,
        change_type="updated",
        details=fork_point_details(row),
        actor_id=actor_id,
    )
    if resource_kind == "entity":
        _clone_geo_position(session, logical_id=row.id, working=working, branch_id=branch_id)
    return working


def copied_attributes(model: Any, kept: frozenset[str] = IDENTITY_COLUMNS) -> list[str]:
    """The mapped attributes a copy of ``model`` carries: every column but ``kept``.

    Attribute names, not column names: ``files.metadata`` and
    ``documents.metadata`` map to ``extra_metadata``, and ``metadata`` on a
    model instance is SQLModel's table registry.
    """

    return [
        attribute.key
        for attribute in sa_inspect(model).column_attrs
        if attribute.columns[0].key not in kept
    ]


def branch_kind_scope_clause(model: Any, *, resource_kind: str) -> ColumnElement[bool]:
    """The read overlay for a branch-scoped table that has no asset kind.

    ``branch_scope_clause`` derives the resource kind from the asset registry,
    so for an unregistered table it degenerates to "Main rows OR mine" and a
    branch sees both the inherited row and its own working copy. Tables that
    name their own resource kind pass it here and get the real rule: own rows,
    plus Main rows this branch has not replaced.
    """

    branch_id = current_project_branch_id()
    if branch_id is None:
        return main_owned_clause(model)
    replaced_on_branch = exists(
        select(ProjectBranchChange.id).where(
            ProjectBranchChange.branch_id == branch_id,
            ProjectBranchChange.resource_kind == resource_kind,
            ProjectBranchChange.logical_resource_id == col(model.id),
        )
    )
    return or_(
        owned_by_clause(model, branch_id),
        main_owned_clause(model) & ~replaced_on_branch,
    )


def visible_row_for_kind(
    session: Session,
    model: Any,
    row_id: uuid.UUID,
    *,
    resource_kind: str,
) -> Any | None:
    """Resolve a caller-supplied id for a table that has no asset kind.

    The counterpart of ``visible_scoped_row_or_none`` for resource kinds the
    asset registry does not know. Callers keep holding the logical (Main) id
    after a branch forks the row, because a working copy is a new row with a
    new id; following the change link is what keeps a second edit in the same
    branch from reporting that the resource disappeared. A branch that deleted
    the row sees nothing.
    """

    branch_id = current_project_branch_id()
    if branch_id is not None:
        change = session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch_id)
            .where(ProjectBranchChange.resource_kind == resource_kind)
            .where(ProjectBranchChange.logical_resource_id == row_id)
            .execution_options(include_all_project_branches=True)
        ).first()
        if change is not None:
            if change.change_type == "deleted":
                return None
            return session.exec(
                select(model)
                .where(col(model.id) == change.resource_id)
                .where(col(model.project_branch_id) == branch_id)
                .execution_options(include_all_project_branches=True)
            ).first()
    return session.exec(
        select(model)
        .where(col(model.id) == row_id)
        .where(branch_kind_scope_clause(model, resource_kind=resource_kind))
    ).first()


def record_branch_deletion(
    session: Session,
    row: Any,
    *,
    resource_kind: str,
    display_name: str,
    extra_details: dict[str, Any] | None = None,
    actor_id: uuid.UUID | None = None,
) -> None:
    """Delete a row in the checked-out branch without destroying Main's.

    On Main this is a plain delete. Inside a branch an inherited row is
    tombstoned against its logical id, which hides it for this branch and lets
    merge carry the removal to Main. When the branch had already forked the
    row, the working copy is dropped and its existing "updated" change is
    rewritten in place as "deleted", so merge does not go looking for a
    working copy that no longer exists.
    """

    branch_id = current_project_branch_id()
    if branch_id is None:
        session.delete(row)
        return
    if not (is_main_owned(row) or is_owned_by(row, branch_id)):
        raise ValueError("resource belongs to another project branch")
    logical_id = row.id
    details: dict[str, Any] = {}
    if is_owned_by(row, branch_id):
        change = session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch_id)
            .where(ProjectBranchChange.resource_kind == resource_kind)
            .where(ProjectBranchChange.resource_id == row.id)
            .execution_options(include_all_project_branches=True)
        ).first()
        if change is not None:
            logical_id = change.logical_resource_id
            # A working-copy deletion is still based on the Main snapshot from
            # the original fork. Keep that branch-point evidence so preflight
            # can distinguish a safe delete from a Main row changed later.
            details = dict(change.details or {})
    details.update(extra_details or {})
    record_branch_change(
        session,
        project_id=row.project_id,
        tenant_id=getattr(row, "tenant_id", None),
        resource_kind=resource_kind,
        resource_id=row.id,
        logical_resource_id=logical_id,
        display_name=display_name,
        change_type="deleted",
        details=details,
        actor_id=actor_id,
    )
    if is_owned_by(row, branch_id):
        session.delete(row)


def _clone_geo_position(
    session: Session,
    *,
    logical_id: uuid.UUID,
    working: Any,
    branch_id: uuid.UUID,
) -> None:
    """Carry an entity's map position onto its branch working copy.

    A working copy gets a NEW physical id, and ``entity_geo_positions`` is
    exact-branch-scoped, so without this the copy has no placement row and the
    facility disappears from the branch's map the moment anyone edits it -- the
    opposite of what an edit was supposed to do. Placement is derived, so this
    is a copy of derived state and not a promotion: the Main row is untouched.
    """

    from backend.models.knowledge.entity_geo_positions import EntityGeoPosition

    main_position: Any = session.exec(
        select(EntityGeoPosition)
        .where(col(EntityGeoPosition.entity_id) == logical_id)
        .where(main_owned_clause(EntityGeoPosition))
        .execution_options(include_all_project_branches=True)
    ).first()
    if main_position is None:
        return
    values = {
        column.key: copy.deepcopy(getattr(main_position, column.key))
        for column in main_position.__table__.columns
        if column.key not in IDENTITY_COLUMNS and column.key != "entity_id"
    }
    session.add(EntityGeoPosition(**values, entity_id=working.id, project_branch_id=branch_id))


def record_working_copy_change(
    session: Session,
    row: Any,
    *,
    resource_kind: str,
    display_name: str,
    change_type: str = "updated",
    details: dict[str, Any] | None = None,
    actor_id: uuid.UUID | None = None,
    row_fingerprint: str | None = None,
) -> None:
    branch_id = current_project_branch_id()
    if branch_id is None:
        return
    existing = session.exec(
        select(ProjectBranchChange)
        .where(ProjectBranchChange.branch_id == branch_id)
        .where(ProjectBranchChange.resource_kind == resource_kind)
        .where(ProjectBranchChange.resource_id == row.id)
        .execution_options(include_all_project_branches=True)
    ).first()
    record_branch_change(
        session,
        project_id=row.project_id,
        tenant_id=getattr(row, "tenant_id", None),
        resource_kind=resource_kind,
        resource_id=row.id,
        logical_resource_id=existing.logical_resource_id if existing is not None else row.id,
        display_name=display_name,
        change_type=change_type,
        details={**(existing.details if existing is not None else {}), **(details or {})},
        actor_id=actor_id,
        row_fingerprint=row_fingerprint,
    )


def entity_fork_origins(
    session: Session, *, project_id: uuid.UUID, entity_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Entity working-copy id -> the Main entity it was forked from.

    Keyed on the working copy itself, so it answers on any branch of the
    project (and on a merge's residual branch) whatever scope is checked out.
    Main's own entities and tombstones (resource id equal to its logical id)
    are absent.
    """

    ids = list(dict.fromkeys(entity_ids))
    if not ids:
        return {}
    return dict(
        session.exec(
            select(
                col(ProjectBranchChange.resource_id),
                col(ProjectBranchChange.logical_resource_id),
            )
            .where(
                ProjectBranchChange.project_id == project_id,
                ProjectBranchChange.resource_kind == "entity",
                col(ProjectBranchChange.resource_id).in_(ids),
                col(ProjectBranchChange.resource_id)
                != col(ProjectBranchChange.logical_resource_id),
            )
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def branch_entity_forks(
    session: Session, *, branch_id: uuid.UUID, project_id: uuid.UUID
) -> dict[uuid.UUID, uuid.UUID]:
    """Every entity working copy ``branch_id`` holds -> the Main entity it forked.

    For sweeps that cannot start from an id list. Bounded by the branch's own
    entity forks, not by the project's entity count. Tombstones are absent.
    """

    return dict(
        session.exec(
            select(
                col(ProjectBranchChange.resource_id),
                col(ProjectBranchChange.logical_resource_id),
            )
            .where(
                ProjectBranchChange.branch_id == branch_id,
                ProjectBranchChange.project_id == project_id,
                ProjectBranchChange.resource_kind == "entity",
                col(ProjectBranchChange.resource_id)
                != col(ProjectBranchChange.logical_resource_id),
            )
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def logical_resource_ids_for_branch(
    session: Session,
    *,
    branch_id: uuid.UUID,
    project_id: uuid.UUID,
    resource_kind: str,
    resource_ids: set[uuid.UUID],
) -> dict[uuid.UUID, uuid.UUID]:
    """Map branch working-copy ids to their stable Main identities.

    A branch-local relationship may point at an entity working copy even when
    that entity edit is not part of the commit. The pointer is still valid: the
    branch change ledger records which Main entity the copy represents. Merge
    and preflight use this mapping so reverting an unwanted entity edit does
    not force every otherwise-valid adjacent relationship out of the commit.

    Once a merge has joined the branch to Main, the ledger rows of its
    uncommitted working copies live on the merge's residual branch; they are
    read from there too, so a promotion in the flip still resolves them.
    """

    if not resource_ids:
        return {}
    from backend.models.project_main_members import ProjectMainMember

    residual = (
        select(ProjectMainMember.residual_branch_id)
        .where(ProjectMainMember.branch_id == branch_id)
        .scalar_subquery()
    )
    rows = session.exec(
        select(
            ProjectBranchChange.resource_id,
            ProjectBranchChange.logical_resource_id,
        )
        .where(
            or_(
                col(ProjectBranchChange.branch_id) == branch_id,
                col(ProjectBranchChange.branch_id) == residual,
            )
        )
        .where(ProjectBranchChange.project_id == project_id)
        .where(ProjectBranchChange.resource_kind == resource_kind)
        .where(col(ProjectBranchChange.resource_id).in_(resource_ids))
        .execution_options(include_all_project_branches=True)
    ).all()
    return {
        resource_id: logical_resource_id
        for resource_id, logical_resource_id in rows
        if resource_id != logical_resource_id
    }


__all__ = [
    "branch_kind_scope_clause",
    "ensure_working_copy",
    "logical_resource_ids_for_branch",
    "record_branch_deletion",
    "record_working_copy_change",
    "visible_row_for_kind",
]
