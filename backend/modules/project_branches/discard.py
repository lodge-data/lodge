"""Safely discard uncommitted graph working copies from a project branch."""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Sequence
from typing import Any

from sqlalchemy import delete, func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.modules.ontology.entity_tombstones import TombstoneReason, tombstone_entities
from backend.modules.project_branches.stage_state import is_staged, load_stage_state

# Branch-owned rows discard can remove, in deletion order: referrers before
# the entities they point at. The ``ontology_operation`` kind is shared by
# operation type definitions and operation runs (branch_resource_integrity);
# discard handles the run, the execution record of an action taken against an
# entity on this branch, which holds its target through a RESTRICT foreign
# key so the entity cannot go without it.
_GRAPH_MODELS: dict[str, Any] = {
    "ontology_operation": OntologyOperationRun,
    "relationship": EntityRelationship,
    "entity": Entity,
}
DISCARDABLE_KINDS = frozenset(_GRAPH_MODELS)

# Branch-owned rows that reference an entity and must be discarded with it.
_ENTITY_REFERRERS: tuple[tuple[str, str, Any, tuple[Any, ...]], ...] = (
    (
        "relationship",
        "relationships",
        EntityRelationship,
        (EntityRelationship.from_entity_id, EntityRelationship.to_entity_id),
    ),
    (
        "ontology_operation",
        "operation runs",
        OntologyOperationRun,
        (OntologyOperationRun.target_entity_id,),
    ),
)


def summarize_unsettled_archived_entity_overlays(
    session: Session,
    *,
    branch: ProjectBranch,
    retaining_uncommitted: bool = False,
) -> tuple[int, list[str]]:
    """Count every archived unsettled copy in the same scan as five examples.

    Driven from the branch's unsettled entity changes (a partial index), not
    from its entities: a large branch has millions of committed, archived
    entities, and walking them to find the few unsettled ones took minutes
    of every merge's readiness checks.

    Once a merge acknowledges the drafts it will retain, count only overlays
    that cannot move with those drafts.
    """

    unsettled = select(ProjectBranchChange.resource_id).where(
        ProjectBranchChange.branch_id == branch.id,
        ProjectBranchChange.resource_kind == "entity",
        or_(
            col(ProjectBranchChange.committed_fingerprint).is_(None),
            col(ProjectBranchChange.after_fingerprint).is_distinct_from(
                ProjectBranchChange.committed_fingerprint
            ),
        ),
    )
    if retaining_uncommitted:
        # A pending version is part of the acknowledged count. The layered
        # merge evicts non-deletion drafts and their facts to the residual branch.
        unsettled = unsettled.where(
            or_(
                col(ProjectBranchChange.committed_fingerprint).is_not(None),
                col(ProjectBranchChange.after_fingerprint).is_(None),
                col(ProjectBranchChange.change_type) == "deleted",
            )
        )
    pending = unsettled.cte("unsettled_entity_changes").prefix_with("MATERIALIZED")
    rows = session.exec(
        select(Entity.canonical_name, func.count().over())
        .join(pending, pending.c.resource_id == col(Entity.id))
        .where(
            col(Entity.project_branch_id) == branch.id,
            col(Entity.archived_at).is_not(None),
        )
        .limit(5)
        .execution_options(include_all_project_branches=True)
    ).all()
    return (int(rows[0][1]), [name for name, _ in rows]) if rows else (0, [])


def discard_uncommitted_graph_changes(
    session: Session,
    *,
    branch: ProjectBranch,
    changes: Sequence[ProjectBranchChange],
    actor_id: uuid.UUID | None = None,
) -> dict[str, object]:
    """Restore Main visibility by dropping exact uncommitted graph overlays.

    This is deliberately narrower than branch purge. Only unstaged changes that
    have never been committed are eligible, and only branch-owned entity and
    relationship rows are removed. Main rows are never mutated. Each entity row
    removed leaves a tombstone.
    """

    if branch.status != "active" or branch.archived_at is not None:
        raise ValueError("discard requires an active project branch")
    if not changes:
        raise ValueError("select at least one uncommitted graph change to discard")
    selected = {change.id: change for change in changes}
    if len(selected) != len(changes):
        raise ValueError("duplicate branch changes were selected")
    stage = load_stage_state(session, branch.id)

    for change in selected.values():
        if change.branch_id != branch.id or change.project_id != branch.project_id:
            raise ValueError("cannot discard a change from another project branch")
        if change.resource_kind not in _GRAPH_MODELS:
            raise ValueError(
                "discard_uncommitted supports only entity, relationship, and operation run changes"
            )
        if is_staged(change, stage) or change.committed_fingerprint is not None:
            raise ValueError(
                f"{change.display_name!r} is staged or committed; unstage it or use revert"
            )
        if change.resource_kind == "ontology_operation" and not _is_branch_run(
            session, branch=branch, resource_id=change.resource_id
        ):
            raise ValueError(
                f"{change.display_name!r} is an operation type definition, not a run; "
                "revert that change instead of discarding it"
            )
        if change.logical_resource_id != change.resource_id:
            model = _GRAPH_MODELS[change.resource_kind]
            main_exists = session.exec(
                select(col(model.id))
                .where(
                    col(model.id) == change.logical_resource_id,
                    main_owned_clause(model),
                )
                .execution_options(include_all_project_branches=True)
            ).first()
            if main_exists is None:
                raise ValueError(
                    f"{change.display_name!r} lost its Main resource; rebase before discarding"
                )

    by_kind: dict[str, list[ProjectBranchChange]] = {kind: [] for kind in _GRAPH_MODELS}
    for change in selected.values():
        by_kind[change.resource_kind].append(change)
    entity_resource_ids = {change.resource_id for change in by_kind["entity"]}
    for resource_kind, label, model, columns in _ENTITY_REFERRERS if entity_resource_ids else ():
        dependent_ids = set(
            session.exec(
                select(col(model.id))
                .where(
                    col(model.project_branch_id) == branch.id,
                    or_(*(col(column).in_(entity_resource_ids) for column in columns)),
                )
                .execution_options(include_all_project_branches=True)
            ).all()
        )
        _require_dependents_selected(
            session,
            branch=branch,
            resource_kind=resource_kind,
            label=label,
            unselected=dependent_ids - {change.resource_id for change in by_kind[resource_kind]},
        )

    removed_rows: Counter[str] = Counter()
    for resource_kind, model in _GRAPH_MODELS.items():
        resource_ids = {
            change.resource_id
            for change in by_kind[resource_kind]
            if change.change_type != "deleted"
        }
        if not resource_ids:
            continue
        if model is Entity:
            tombstone_entities(
                session,
                resource_ids,
                reason=TombstoneReason.BRANCH_CHANGE_DISCARDED,
                actor_id=actor_id,
            )
        result = session.exec(
            delete(model).where(
                col(model.id).in_(resource_ids),
                col(model.project_branch_id) == branch.id,
            )
        )
        removed = int(result.rowcount or 0)
        if removed != len(resource_ids):
            raise ValueError(
                f"expected {len(resource_ids)} branch-owned {resource_kind} rows, found {removed}"
            )
        removed_rows[resource_kind] = removed

    removed_changes = session.exec(
        delete(ProjectBranchChange).where(
            col(ProjectBranchChange.branch_id) == branch.id,
            col(ProjectBranchChange.id).in_(set(selected)),
        )
    )
    if int(removed_changes.rowcount or 0) != len(selected):
        raise ValueError("the branch change ledger moved during discard")
    try:
        session.flush()
    except IntegrityError as exc:
        raise ValueError(_still_referenced_message(exc)) from exc
    return {
        "discarded_changes": len(selected),
        "discarded_rows": dict(sorted(removed_rows.items())),
    }


def _is_branch_run(session: Session, *, branch: ProjectBranch, resource_id: Any) -> bool:
    return (
        session.exec(
            select(col(OntologyOperationRun.id))
            .where(
                col(OntologyOperationRun.id) == resource_id,
                col(OntologyOperationRun.project_branch_id) == branch.id,
            )
            .execution_options(include_all_project_branches=True)
        ).first()
        is not None
    )


def _require_dependents_selected(
    session: Session,
    *,
    branch: ProjectBranch,
    resource_kind: str,
    label: str,
    unselected: set[Any],
) -> None:
    """Refuse an entity discard whose branch-owned referrers were not selected.

    The message carries the referrers' *change* ids, which is what the next
    ``discard_uncommitted`` call takes, and says when a referrer is committed,
    because a committed one has to be reverted before it can be discarded.
    Listing row ids here sent an agent through five failed calls: it passed
    them back as change ids and was told the changes did not exist.
    """

    if not unselected:
        return
    changes = list(
        session.exec(
            select(ProjectBranchChange)
            .where(
                ProjectBranchChange.branch_id == branch.id,
                ProjectBranchChange.resource_kind == resource_kind,
                col(ProjectBranchChange.resource_id).in_(unselected),
            )
            .order_by(col(ProjectBranchChange.display_name))
        ).all()
    )
    committed = [change for change in changes if change.committed_fingerprint is not None]
    uncommitted = [change for change in changes if change.committed_fingerprint is None]
    parts = [
        f"the selected entities are still referenced by {len(unselected)} {label} on this branch"
    ]
    if uncommitted:
        ids = ", ".join(str(change.id) for change in uncommitted[:5])
        parts.append(f"discard these uncommitted {label} in the same call (change_ids: {ids})")
    if committed:
        ids = ", ".join(str(change.id) for change in committed[:5])
        parts.append(
            f"revert these committed {label} first, then discard them with the entities "
            f"(change_ids: {ids})"
        )
    raise ValueError("; ".join(parts))


def _still_referenced_message(exc: IntegrityError) -> str:
    """Name the table that still points at a discarded row.

    The dependency checks above cover relationships and operation runs; any
    other RESTRICT foreign key surfaces here, and the message must say which
    one rather than blame a dependency that was already handled.
    """

    diag = getattr(getattr(exc, "orig", None), "diag", None)
    table = getattr(diag, "table_name", None) or "another table"
    constraint = getattr(diag, "constraint_name", None)
    where = f"{table} ({constraint})" if constraint else table
    return (
        f"the selected working copies are still referenced from {where}; remove "
        "those rows from the branch before discarding"
    )


__all__ = [
    "DISCARDABLE_KINDS",
    "discard_uncommitted_graph_changes",
    "summarize_unsettled_archived_entity_overlays",
]
