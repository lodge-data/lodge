"""Deterministic structural overlap and scratch-entity checks for project branches.

Runs only when a branch modifies authored schema, operations, or apps so routine
data/pipeline merges incur no extra queries. Uses the same generic overlap rules
as authoring-time guards (``backend.modules.ontology.overlap``) with no
hardcoded domain or customer terms.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.project_branches import ProjectBranch, ProjectBranchChange, ProjectBranchCommit
from backend.modules.ontology.overlap import (
    overlapping_operation_types,
    overlapping_relationship_types,
)
from backend.modules.project_branches.branch_checks_global import check
from backend.modules.project_branches.commit_tree import tree_subquery

PARALLEL_RELATIONSHIP_TYPES_CHECK = "parallel_relationship_types"
OVERLAPPING_OPERATION_TYPES_CHECK = "overlapping_operation_types"
BRANCH_SAMPLE_ENTITIES_CHECK = "branch_sample_entities"

OVERLAP_CHECK_NAMES = frozenset(
    {
        PARALLEL_RELATIONSHIP_TYPES_CHECK,
        OVERLAPPING_OPERATION_TYPES_CHECK,
    }
)

_AUTHORED_CHANGE_KINDS = frozenset(
    {"app_workspace", "entity_type", "relationship_type", "ontology_operation"}
)
_SAMPLE_ENTITY_MAX = 25


def _committed_ids_by_kind(
    session: Session,
    commit: ProjectBranchCommit,
    kinds: frozenset[str],
) -> dict[str, set[uuid.UUID]]:
    tree = tree_subquery(commit, name="overlap_tree")
    rows = session.exec(
        select(tree.c.resource_kind, tree.c.resource_id).where(
            tree.c.resource_kind.in_(kinds),
            tree.c.change_type != "deleted",
        )
    ).all()
    grouped: dict[str, set[uuid.UUID]] = {}
    for resource_kind, resource_id in rows:
        grouped.setdefault(str(resource_kind), set()).add(resource_id)
    return grouped


def _has_authored_branch_changes(
    session: Session,
    branch: ProjectBranch,
    commit: ProjectBranchCommit | None,
    committed_ids: dict[str, set[uuid.UUID]] | None,
) -> bool:
    if commit is not None and committed_ids is not None:
        return any(bool(committed_ids.get(kind)) for kind in _AUTHORED_CHANGE_KINDS)
    hit = session.exec(
        select(ProjectBranchChange.id)
        .where(
            ProjectBranchChange.branch_id == branch.id,
            col(ProjectBranchChange.resource_kind).in_(_AUTHORED_CHANGE_KINDS),
            ProjectBranchChange.change_type != "deleted",
        )
        .limit(1)
    ).first()
    return hit is not None


def _parallel_relationship_types_check(
    session: Session,
    branch: ProjectBranch,
    rel_ids: set[uuid.UUID] | None,
) -> dict[str, Any] | None:
    if rel_ids is not None and not rel_ids:
        return None
    stmt = (
        select(RelationshipTypeDefinition)
        .where(
            RelationshipTypeDefinition.project_id == branch.project_id,
            RelationshipTypeDefinition.project_branch_id == branch.id,
            col(RelationshipTypeDefinition.deprecated_at).is_(None),
        )
        .execution_options(include_all_project_branches=True)
    )
    if rel_ids is not None:
        stmt = stmt.where(col(RelationshipTypeDefinition.id).in_(rel_ids))
    branch_rows = session.exec(stmt.order_by(RelationshipTypeDefinition.name)).all()
    if not branch_rows:
        return None

    examples: list[str] = []
    for row in branch_rows:
        overlaps = overlapping_relationship_types(
            session,
            project_id=branch.project_id,
            from_entity_type=row.from_entity_type,
            to_entity_type=row.to_entity_type,
            exclude_id=row.id,
            exclude_name=row.name,
            scope="main",
        )
        if not overlaps:
            continue
        siblings = ", ".join(
            f"{item['name']} (cross-project)" if item["cross_project"] else str(item["name"])
            for item in overlaps[:4]
        )
        examples.append(
            f"{row.name} ({row.from_entity_type} -> {row.to_entity_type}) overlaps Main: {siblings}"
        )
    if not examples:
        return None
    detail = (
        f"{len(examples)} new relationship type(s) share endpoints with existing Main "
        "relationship types. Reuse Main's canonical link (including cross-project links) "
        "or acknowledge the overlap to merge anyway."
    )
    return {
        **check(
            PARALLEL_RELATIONSHIP_TYPES_CHECK,
            False,
            detail,
            examples=examples[:5],
            count=len(examples),
        ),
        "reconcilable": True,
        "explain": True,
    }


def _overlapping_operation_types_check(
    session: Session,
    branch: ProjectBranch,
    op_ids: set[uuid.UUID] | None,
) -> dict[str, Any] | None:
    if op_ids is not None and not op_ids:
        return None
    stmt = (
        select(OntologyOperationTypeDefinition)
        .where(
            OntologyOperationTypeDefinition.project_id == branch.project_id,
            OntologyOperationTypeDefinition.project_branch_id == branch.id,
            OntologyOperationTypeDefinition.status == "active",
        )
        .execution_options(include_all_project_branches=True)
    )
    if op_ids is not None:
        stmt = stmt.where(col(OntologyOperationTypeDefinition.id).in_(op_ids))
    branch_rows = session.exec(stmt.order_by(OntologyOperationTypeDefinition.name)).all()
    if not branch_rows:
        return None

    examples: list[str] = []
    for row in branch_rows:
        overlaps = overlapping_operation_types(
            session,
            project_id=branch.project_id,
            target_entity_type=row.target_entity_type,
            effect_schema=row.effect_schema,
            exclude_id=row.id,
            exclude_name=row.name,
            scope="main",
        )
        if not overlaps:
            continue
        siblings = ", ".join(str(item["name"]) for item in overlaps[:4])
        examples.append(f"{row.name} (on {row.target_entity_type}) overlaps Main: {siblings}")
    if not examples:
        return None
    detail = (
        f"{len(examples)} new operation type(s) duplicate the graph write footprint of "
        "existing Main operations. Reuse or extend Main's canonical operations, or "
        "acknowledge the overlap to merge anyway."
    )
    return {
        **check(
            OVERLAPPING_OPERATION_TYPES_CHECK,
            False,
            detail,
            examples=examples[:5],
            count=len(examples),
        ),
        "reconcilable": True,
        "explain": True,
    }


def _branch_sample_entities_check(
    session: Session,
    branch: ProjectBranch,
    entity_ids: set[uuid.UUID] | None,
    *,
    include_details: bool,
) -> dict[str, Any] | None:
    """Advisory check: manually created entities without source provenance on an authored branch."""

    if entity_ids is not None and not entity_ids:
        return None
    stmt = (
        select(Entity.id, Entity.canonical_name, Entity.source_locator)
        .where(
            Entity.project_id == branch.project_id,
            Entity.project_branch_id == branch.id,
            col(Entity.archived_at).is_(None),
            col(Entity.source_mapping_id).is_(None),
            col(Entity.source_asset_id).is_(None),
        )
        .execution_options(include_all_project_branches=True)
    )
    if entity_ids is not None:
        stmt = stmt.where(col(Entity.id).in_(entity_ids))
    # JSONB columns may store SQL NULL, JSON null, or {} when unset; check in Python.
    candidates = session.exec(
        stmt.order_by(Entity.canonical_name).limit(_SAMPLE_ENTITY_MAX * 2 + 1)
    ).all()
    rows = [(eid, name) for eid, name, locator in candidates if not locator]
    if not rows or len(rows) > _SAMPLE_ENTITY_MAX:
        return None
    count = len(rows)
    examples = [str(name) for _, name in rows[:5] if name] if include_details else None
    detail = (
        f"This authored branch also adds {count} manually created record(s) without source "
        "provenance. Confirm you intend to merge them into Main or remove scratch test records."
    )
    return {
        **check(BRANCH_SAMPLE_ENTITIES_CHECK, True, detail, examples=examples, count=count),
        "informational": True,
        "reconcilable": True,
    }


def branch_overlap_checks(
    session: Session,
    branch: ProjectBranch,
    *,
    commit: ProjectBranchCommit | None = None,
    include_details: bool = True,
) -> list[dict[str, Any]]:
    """Return structural overlap and sample-entity checks for an authored branch.

    When ``commit`` is supplied (merge readiness), only resources in that commit
    are inspected. When ``commit`` is ``None`` (branch review), all active
    branch-owned changes are inspected so issues surface before commit.
    """

    committed_ids = (
        _committed_ids_by_kind(session, commit, _AUTHORED_CHANGE_KINDS | {"entity"})
        if commit is not None
        else None
    )
    if not _has_authored_branch_changes(session, branch, commit, committed_ids):
        return []

    checks: list[dict[str, Any]] = []
    rel_check = _parallel_relationship_types_check(
        session,
        branch,
        committed_ids.get("relationship_type", set()) if committed_ids is not None else None,
    )
    if rel_check is not None:
        checks.append(rel_check)

    op_check = _overlapping_operation_types_check(
        session,
        branch,
        committed_ids.get("ontology_operation", set()) if committed_ids is not None else None,
    )
    if op_check is not None:
        checks.append(op_check)

    sample_check = _branch_sample_entities_check(
        session,
        branch,
        committed_ids.get("entity", set()) if committed_ids is not None else None,
        include_details=include_details,
    )
    if sample_check is not None:
        checks.append(sample_check)

    return checks


__all__ = [
    "BRANCH_SAMPLE_ENTITIES_CHECK",
    "OVERLAP_CHECK_NAMES",
    "OVERLAPPING_OPERATION_TYPES_CHECK",
    "PARALLEL_RELATIONSHIP_TYPES_CHECK",
    "branch_overlap_checks",
]
