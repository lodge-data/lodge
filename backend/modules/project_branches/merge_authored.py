"""Promote authored resources that have no asset kind (``branch_authored_kinds``).

Functions, operational rules, site models and the project ontology schema are
change-tracked like any other branch resource, so a commit carries them and the
merge promotes each one per change. What differs is what promotion must fix up
so the row still works on Main:

- a function keeps its id, because workflow nodes reference it by id; a Main
  function that took the same name after the fork refuses the promotion;
- an operational rule brings the branch-created action definition it proposes,
  and starts on Main with no firing history;
- a site model version is renumbered after Main's versions of the same
  facility, brings its source file, entity geometries, frame transforms with
  their reviews and the projection runs they cite, and points at stable Main
  entities;
- a branch ontology schema exists only because Main had none when it was
  written; if Main has one now, the branch's local types and references are
  folded into it instead of creating a second row.

Rows a promoted resource depends on are promoted with it even when they were
not staged, as operation types are for promoted operation runs: the alternative
is a Main row that points at something the purge is about to delete.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import (
    is_main_owned,
    is_owned_by,
    main_owned_clause,
    owned_by_clause,
)
from backend.models.automation import Function
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import OntologySchema
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.operational_rules import OperationalRule
from backend.models.knowledge.site_models import (
    SiteModelEntityGeometry,
    SiteModelVersion,
    SpatialFrameTransform,
)
from backend.models.knowledge.spatial_transform_reviews import SpatialFrameTransformReview
from backend.models.pipelines.definitions import ManagedPipelineNode
from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.modules.project_branches.copy_on_write import logical_resource_ids_for_branch
from backend.modules.project_branches.merge_operation_runs import promote_operation_type

AUTHORED_MODELS: dict[str, Any] = {
    "function": Function,
    "operational_rule": OperationalRule,
    "site_model": SiteModelVersion,
    "ontology_schema": OntologySchema,
}


def promote_authored_change(
    session: Session,
    branch: ProjectBranch,
    *,
    resource_kind: str,
    resource_id: uuid.UUID,
    run: ProjectBranchMergeRun | None,
) -> None:
    """Promote one committed authored resource created or edited in the branch."""

    row = _branch_row(session, AUTHORED_MODELS[resource_kind], resource_id)
    if row is None:
        raise ValueError(f"{resource_kind} {resource_id} no longer exists")
    if is_main_owned(row):
        # Already promoted in this merge as a dependency of another resource.
        return
    if not is_owned_by(row, branch.id):
        raise ValueError(f"{resource_kind} {resource_id} belongs to another branch")
    if isinstance(row, Function):
        _promote_function(session, row)
    elif isinstance(row, OperationalRule):
        _promote_rule(session, branch, row)
    elif isinstance(row, SiteModelVersion):
        _promote_site_model(session, branch, row, run)
    else:
        _promote_schema(session, branch, row)


def promote_workflow_functions(
    session: Session,
    *,
    branch_id: uuid.UUID,
    definition_id: uuid.UUID,
) -> None:
    """Bring the branch functions a promoted workflow's nodes run to Main."""

    function_ids: set[uuid.UUID] = set()
    for config in session.exec(
        select(ManagedPipelineNode.config)
        .where(ManagedPipelineNode.definition_id == definition_id)
        .where(ManagedPipelineNode.node_type == "function_run")
        .execution_options(include_all_project_branches=True)
    ).all():
        try:
            function_ids.add(uuid.UUID(str((config or {}).get("function_id"))))
        except ValueError:
            continue
    if not function_ids:
        return
    for function in session.exec(
        select(Function)
        .where(col(Function.id).in_(function_ids))
        .where(owned_by_clause(Function, branch_id))
        .execution_options(include_all_project_branches=True)
    ).all():
        _promote_function(session, function)


def _promote_function(session: Session, function: Function) -> None:
    taken = session.exec(
        select(Function.id)
        .where(Function.project_id == function.project_id)
        .where(Function.name == function.name)
        .where(col(Function.archived_at).is_(None))
        .where(main_owned_clause(Function))
        .execution_options(include_all_project_branches=True)
    ).first()
    if taken is not None and function.archived_at is None:
        raise ValueError(f"Main already has a function named {function.name!r}")
    function.project_branch_id = None
    session.add(function)


def _promote_rule(session: Session, branch: ProjectBranch, rule: OperationalRule) -> None:
    operation_type_id = _logical_ids(
        session, branch, "ontology_operation", {rule.operation_type_id}
    )[rule.operation_type_id]
    promote_operation_type(session, branch_id=branch.id, operation_type_id=operation_type_id)
    rule.operation_type_id = operation_type_id
    # Branch firings stay with the branch; Main schedules the rule afresh.
    rule.last_fired_bucket = None
    rule.next_fire_at = None
    rule.project_branch_id = None
    session.add(rule)


def _promote_site_model(
    session: Session,
    branch: ProjectBranch,
    model: SiteModelVersion,
    run: ProjectBranchMergeRun | None,
) -> None:
    geometries = _branch_children(session, SiteModelEntityGeometry, model.id, branch.id)
    transforms = _branch_children(session, SpatialFrameTransform, model.id, branch.id)
    entity_ids = {model.facility_entity_id}
    entity_ids.update(geometry.entity_id for geometry in geometries)
    for transform in transforms:
        entity_ids.update((transform.child_entity_id, transform.parent_entity_id))
    entities = _logical_ids(session, branch, "entity", entity_ids)
    file_ids = {model.source_file_id}
    file_ids.update(g.source_file_id for g in geometries if g.source_file_id is not None)
    files = _promote_files(session, branch, file_ids, run)

    facility_id = entities[model.facility_entity_id]
    # Branch version numbers restart at Main's count at checkout; place every
    # promoted version after the versions Main had when this merge began, in
    # the branch's own order.
    bases: dict[tuple[uuid.UUID, uuid.UUID], int] = session.info.setdefault(
        "site_model_version_bases", {}
    )
    base = bases.get((branch.id, facility_id))
    if base is None:
        base = bases[(branch.id, facility_id)] = int(
            session.exec(
                select(func.coalesce(func.max(SiteModelVersion.version), 0))
                .where(SiteModelVersion.project_id == model.project_id)
                .where(SiteModelVersion.facility_entity_id == facility_id)
                .where(main_owned_clause(SiteModelVersion))
                .execution_options(include_all_project_branches=True)
            ).one()
        )
    if model.activated_at is not None:
        # One active version per facility: the branch's choice replaces Main's.
        session.exec(  # type: ignore[call-overload]
            update(SiteModelVersion)
            .where(col(SiteModelVersion.project_id) == model.project_id)
            .where(col(SiteModelVersion.facility_entity_id) == facility_id)
            .where(main_owned_clause(SiteModelVersion))
            .values(activated_at=None)
        )
    model.version = base + model.version
    model.facility_entity_id = facility_id
    model.source_file_id = files[model.source_file_id]
    model.project_branch_id = None
    session.add(model)
    for geometry in geometries:
        geometry.entity_id = entities[geometry.entity_id]
        if geometry.source_file_id is not None:
            geometry.source_file_id = files[geometry.source_file_id]
    for transform in transforms:
        transform.child_entity_id = entities[transform.child_entity_id]
        transform.parent_entity_id = entities[transform.parent_entity_id]
    for child in (*geometries, *transforms):
        child.project_branch_id = None
        session.add(child)
    if transforms:
        # A review is the engineering decision on a transform; it decides the
        # transform's effective status, so it travels with the transform.
        session.exec(  # type: ignore[call-overload]
            update(SpatialFrameTransformReview)
            .where(col(SpatialFrameTransformReview.transform_id).in_([t.id for t in transforms]))
            .where(owned_by_clause(SpatialFrameTransformReview, branch.id))
            .values(project_branch_id=None)
        )
    # A branch projection run left behind would be purged and cascade away
    # the geometry and transforms that cite it.
    run_ids = {child.projection_run_id for child in (*geometries, *transforms)}
    if run_ids:
        session.exec(  # type: ignore[call-overload]
            update(OntologyProjectionRun)
            .where(col(OntologyProjectionRun.id).in_(run_ids))
            .where(owned_by_clause(OntologyProjectionRun, branch.id))
            .values(project_branch_id=None)
        )


def _promote_schema(session: Session, branch: ProjectBranch, schema: OntologySchema) -> None:
    main = session.exec(
        select(OntologySchema)
        .where(OntologySchema.project_id == schema.project_id)
        .where(main_owned_clause(OntologySchema))
        .execution_options(include_all_project_branches=True)
    ).first()
    if main is None:
        schema.project_branch_id = None
        session.add(schema)
        return
    # Main created its schema after the fork. Main's definitions win a name
    # collision: Main has already been extracting with them.
    main.entity_types = _union_by_name(main.entity_types, schema.entity_types)
    main.relationship_types = _union_by_name(main.relationship_types, schema.relationship_types)
    session.add(main)
    session.delete(schema)


def _promote_files(
    session: Session,
    branch: ProjectBranch,
    file_ids: set[uuid.UUID],
    run: ProjectBranchMergeRun | None,
) -> dict[uuid.UUID, uuid.UUID]:
    """Stable Main ids for the files a promoted row cites, promoting new ones."""

    from backend.modules.project_branches.merge_entries import MergeCommitEntry
    from backend.modules.project_branches.merge_resources import promote_change

    remapped = _logical_ids(session, branch, "file", file_ids)
    for file_id in file_ids:
        if remapped[file_id] != file_id:
            continue
        row = _branch_row(session, FileAsset, file_id)
        if row is None or not is_owned_by(row, branch.id):
            continue
        promote_change(
            session,
            branch,
            MergeCommitEntry(
                id=uuid.uuid4(),
                resource_kind="file",
                resource_id=file_id,
                logical_resource_id=file_id,
                display_name=row.name,
                change_type="created",
                fingerprint="",
            ),
            run=run,
        )
    return remapped


def _logical_ids(
    session: Session,
    branch: ProjectBranch,
    resource_kind: str,
    resource_ids: set[uuid.UUID],
) -> dict[uuid.UUID, uuid.UUID]:
    """Every id mapped to its Main identity; ids that are not working copies map to themselves."""

    working = logical_resource_ids_for_branch(
        session,
        branch_id=branch.id,
        project_id=branch.project_id,
        resource_kind=resource_kind,
        resource_ids=resource_ids,
    )
    return {resource_id: working.get(resource_id, resource_id) for resource_id in resource_ids}


def _union_by_name(main: list[dict], branch: list[dict]) -> list[dict]:
    names = {entry.get("name") for entry in main or []}
    return [*(main or []), *(entry for entry in branch or [] if entry.get("name") not in names)]


def _branch_row(session: Session, model: Any, row_id: uuid.UUID) -> Any:
    return session.exec(
        select(model)
        .where(col(model.id) == row_id)
        .execution_options(include_all_project_branches=True)
    ).first()


def _branch_children(
    session: Session,
    model: Any,
    site_model_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> list[Any]:
    return list(
        session.exec(
            select(model)
            .where(col(model.site_model_id) == site_model_id)
            .where(owned_by_clause(model, branch_id))
            .execution_options(include_all_project_branches=True)
        ).all()
    )


__all__ = ["AUTHORED_MODELS", "promote_authored_change", "promote_workflow_functions"]
