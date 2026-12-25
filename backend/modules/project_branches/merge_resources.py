"""Promote committed branch resources onto stable Main identities."""

from __future__ import annotations

import copy
import uuid
from typing import Any

from sqlalchemy import update
from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, col, select

from backend.core.ontology.branch_fingerprint import IDENTITY_COLUMNS
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.tables.ingestion.replace_lineage import (
    retire_file_lineage,
    working_copy_was_replaced,
)
from backend.models.automation import WorkflowAgentTask
from backend.models.documents.reports import Report
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.pipelines.definitions import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionVersion,
    ManagedPipelineNode,
    ManagedPipelineTrigger,
)
from backend.models.project_branches import ProjectBranch, ProjectBranchMergeRun
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import model_for
from backend.modules.ontology.operations.type_revisions import record_operation_type_revision
from backend.modules.project_branches.copy_on_write import (
    copied_attributes,
)
from backend.modules.project_branches.merge_authored import (
    AUTHORED_MODELS,
    promote_authored_change,
)
from backend.modules.project_branches.merge_children import promote_committed_asset_children
from backend.modules.project_branches.merge_datatables import (
    KEPT_ON_MAIN,
    commit_working_rows,
    merge_datatable_storage,
    merges_by_commit,
)
from backend.modules.project_branches.merge_entries import BranchCommitEntryView
from backend.modules.project_branches.merge_input_writes import merge_input_write
from backend.modules.project_branches.merge_operation_runs import (
    promote_operation_type_dependency,
    remap_operation_targets,
)
from backend.modules.project_branches.merge_operation_types import (
    branch_operation_type_exists,
    main_operation_type_exists,
)
from backend.modules.project_branches.merge_pipeline_graph import merge_pipeline_graph
from backend.modules.project_branches.merge_type_bindings import promote_type_bindings

_SCOPED_MODELS = {
    "workflow_automation": ManagedPipelineDefinition,
    "agent_task": WorkflowAgentTask,
    "entity_type": EntityTypeDefinition,
    "relationship_type": RelationshipTypeDefinition,
    "datatable": DataTable,
    "file": FileAsset,
    "tabular_ontology_mapping": TabularOntologyMapping,
    "report": Report,  # Branch-scoped but not registered.
    "glossary_term": GlossaryTerm,
    **AUTHORED_MODELS,
}


def promote_change(
    session: Session,
    branch: ProjectBranch,
    change: BranchCommitEntryView,
    *,
    committed_entity_ids: set[uuid.UUID] | None = None,
    run: ProjectBranchMergeRun | None = None,
) -> None:
    """Promote a committed asset under the signed-in operator's current authority."""
    if run is not None and (run.branch_id != branch.id or run.project_id != branch.project_id):
        raise ValueError("asset promotion must belong to the merge run's branch")
    with merge_input_write(session, run, change.resource_kind, (change.logical_resource_id,)):
        _promote_change(session, branch, change, committed_entity_ids, run)
        if run is not None:
            session.flush()


def _promote_change(
    session: Session,
    branch: ProjectBranch,
    change: BranchCommitEntryView,
    committed_entity_ids: set[uuid.UUID] | None,
    run: ProjectBranchMergeRun | None,
) -> None:
    # The flip handles entity and relationship edits in set-based batches.
    if change.resource_kind in {"entity", "relationship"}:
        raise ValueError(f"{change.resource_kind} changes merge in the flip, not per change")
    if change.change_type == "deleted":
        _delete_main_resource(session, change)
        return
    if change.logical_resource_id != change.resource_id:
        _merge_working_copy(session, branch, change)
        return
    if change.resource_kind in AUTHORED_MODELS:
        promote_authored_change(
            session,
            branch,
            resource_kind=change.resource_kind,
            resource_id=change.resource_id,
            run=run,
        )
        return
    if _operation_type_already_promoted(session, branch, change):
        return
    model: Any = _SCOPED_MODELS.get(change.resource_kind)
    if change.resource_kind == "ontology_operation" and branch_operation_type_exists(
        session,
        branch_id=branch.id,
        resource_id=change.resource_id,
    ):
        model = OntologyOperationTypeDefinition
    if model is None:
        try:
            model = model_for(change.resource_kind)
        except (KeyError, ValueError) as exc:
            raise ValueError(f"unsupported branch resource kind {change.resource_kind!r}") from exc
    row = session.get(model, change.resource_id)
    if row is None or getattr(row, "project_branch_id", None) != branch.id:
        raise ValueError(f"{change.resource_kind} {change.resource_id} is no longer branch-owned")
    if isinstance(row, OntologyOperationRun):
        remap_operation_targets(
            session,
            branch,
            row,
            committed_entity_ids=committed_entity_ids or set(),
        )
        promote_operation_type_dependency(session, branch_id=branch.id, run=row)
    setattr(row, "project_branch_id", None)
    if isinstance(row, FileAsset) and "project_branch_id" in (row.extra_metadata or {}):
        # The upload stamped its branch; the owner is now Main. A file the
        # branch archived stays archived.
        metadata = dict(row.extra_metadata or {})
        metadata.pop("project_branch_id")
        row.extra_metadata = metadata
        flag_modified(row, "extra_metadata")
    if hasattr(row, "updated_at"):
        # Only the owner changes, so Main lists the resource where the branch
        # did. Materialization runs also compare their completion with a
        # mapping's or datatable's timestamp: a bump would make them stale.
        flag_modified(row, "updated_at")
    promote_committed_asset_children(
        session,
        branch_id=branch.id,
        resource_kind=change.resource_kind,
        row=row,
    )
    if isinstance(row, ManagedPipelineDefinition):
        for child_model in (
            ManagedPipelineDefinitionVersion,
            ManagedPipelineNode,
            ManagedPipelineTrigger,
        ):
            session.exec(  # type: ignore[call-overload]
                update(child_model)
                .where(col(child_model.definition_id) == row.id)
                .where(col(child_model.project_branch_id) == branch.id)
                .values(project_branch_id=None)
            )
    session.add(row)
    # A branch-created type has no Main predecessor, so its declarations are new.
    promote_type_bindings(session, row, previous_geo={}, previous_time={})


def _operation_type_already_promoted(
    session: Session,
    branch: ProjectBranch,
    change: BranchCommitEntryView,
) -> bool:
    """Whether this merge already moved a branch-created action type to Main.

    A promoted run or rule brings the action type it cites to Main first
    (``promote_operation_type``), together with its policy revisions. When
    the type's own committed change comes up afterwards there is nothing
    left to move. The type's id is the branch's own, so a Main-owned row
    with that id can only be this promotion. Editing a newly created type
    before committing can label its change "updated"; ownership is determined
    by its unchanged logical identity, not that display label.
    """

    if (
        change.resource_kind != "ontology_operation"
        or change.logical_resource_id != change.resource_id
    ):
        return False
    if branch_operation_type_exists(session, branch_id=branch.id, resource_id=change.resource_id):
        return False
    return main_operation_type_exists(session, resource_id=change.resource_id)


def _merge_working_copy(
    session: Session,
    branch: ProjectBranch,
    change: BranchCommitEntryView,
) -> None:
    """Apply a copy-on-write resource to its stable Main identity."""

    model: Any
    if change.resource_kind == "ontology_operation":
        model = OntologyOperationTypeDefinition
    else:
        model, _scope_attribute = _resource_model_and_scope(change.resource_kind)
    working = session.exec(
        select(model)
        .where(col(model.id) == change.resource_id)
        .where(col(model.project_branch_id) == branch.id)
        .execution_options(include_all_project_branches=True)
    ).first()
    main = session.exec(
        select(model)
        .where(col(model.id) == change.logical_resource_id)
        .where(main_owned_clause(model))
        .execution_options(include_all_project_branches=True)
    ).first()
    if working is None or main is None:
        raise ValueError(
            f"copy-on-write {change.resource_kind} {change.resource_id} "
            "lost its working or Main row"
        )
    original_live_transaction_id = getattr(main, "live_transaction_id", None)
    # Read before the generic column copy below overwrites it.
    original_geo_binding = dict(getattr(main, "geo_binding", None) or {})
    original_time_binding = dict(getattr(main, "time_binding", None) or {})
    kept = IDENTITY_COLUMNS
    if isinstance(working, ManagedPipelineDefinition):
        kept = kept | {"active_version"}
    replaced_by_upload = False
    if isinstance(working, DataTable):
        kept = kept | KEPT_ON_MAIN
        # Read before the storage merge moves the working copy's versions.
        replaced_by_upload = working_copy_was_replaced(
            session, working_id=working.id, branch_id=branch.id
        )
        working_head = working.live_transaction_id
        if merges_by_commit(working, main):
            original_live_transaction_id = commit_working_rows(
                session, branch=branch, working=working, main=main, fingerprint=change.fingerprint
            )
    for name in copied_attributes(model, kept):
        setattr(main, name, copy.deepcopy(getattr(working, name)))

    if isinstance(working, ManagedPipelineDefinition):
        merge_pipeline_graph(
            session,
            branch_id=branch.id,
            working=working,
            main=main,
        )
    elif isinstance(working, DataTable):
        merge_datatable_storage(
            session,
            branch_id=branch.id,
            working=working,
            main=main,
            previous_head=original_live_transaction_id,
        )
        if replaced_by_upload:
            # The branch replaced the rows a Library File gave Main's table,
            # so that File no longer produces what Main now holds.
            retire_file_lineage(session, main)
        _carry_workbook_seeds(
            session,
            branch_id=branch.id,
            table_ids={working.id, main.id},
            merged_head=working_head,
            main_head=main.live_transaction_id,
        )
    promote_committed_asset_children(
        session,
        branch_id=branch.id,
        resource_kind=change.resource_kind,
        row=main,
        branch_resource_id=working.id,
    )
    session.add(main)
    if isinstance(main, OntologyOperationTypeDefinition):
        # The merge edits Main's operation type in place; its history records
        # the definition Main's runs now execute under.
        record_operation_type_revision(session, main, actor_id=None)
    promote_type_bindings(
        session, main, previous_geo=original_geo_binding, previous_time=original_time_binding
    )


def _carry_workbook_seeds(
    session: Session,
    *,
    branch_id: uuid.UUID,
    table_ids: set[uuid.UUID],
    merged_head: uuid.UUID | None,
    main_head: uuid.UUID | None,
) -> None:
    """Workbooks that held the branch's rows now hold the version Main merged.

    A merge that commits the branch's rows on Main gives Main's table a new
    transaction. A workbook seeded from (or committed to) the branch's head
    holds exactly those rows, so it is current, not stale; without this its
    next materialize would be refused until someone reseeded it. Main's and
    the branch's copies are both moved, so the result does not depend on
    whether the workbook's own merge runs before or after its table's.
    """

    if merged_head is None or main_head is None or merged_head == main_head:
        return
    workbooks = session.exec(
        select(SpreadsheetWorkspace)
        .where(col(SpreadsheetWorkspace.data_source_kind) == "datatable")
        .where(col(SpreadsheetWorkspace.data_source_id).in_(table_ids))
        .where(col(SpreadsheetWorkspace.seeded_transaction_id) == merged_head)
        .where(
            main_owned_clause(SpreadsheetWorkspace)
            | (col(SpreadsheetWorkspace.project_branch_id) == branch_id)
        )
        .execution_options(include_all_project_branches=True)
    ).all()
    for workbook in workbooks:
        workbook.seeded_transaction_id = main_head
        session.add(workbook)


def _delete_main_resource(
    session: Session,
    change: BranchCommitEntryView,
) -> None:
    model, scope_attribute = _resource_model_and_scope(change.resource_kind)
    if change.resource_kind == "ontology_operation" and main_operation_type_exists(
        session,
        resource_id=change.logical_resource_id,
    ):
        model, scope_attribute = OntologyOperationTypeDefinition, "project_branch_id"
    row = session.exec(
        select(model)
        .where(
            col(model.id) == change.logical_resource_id,
            main_owned_clause(getattr(model, scope_attribute)),
        )
        .execution_options(include_all_project_branches=True)
    ).first()
    if row is not None:
        # A branch that deleted a geo-bound type must take those entities off
        # Main's map too; the row is about to disappear, so nothing else could.
        promote_type_bindings(
            session,
            row,
            previous_geo=dict(getattr(row, "geo_binding", None) or {}),
            previous_time=dict(getattr(row, "time_binding", None) or {}),
            removed=True,
        )
        session.delete(row)


def _resource_model_and_scope(resource_kind: str) -> tuple[Any, str]:
    if resource_kind == "entity":
        return Entity, "project_branch_id"
    if resource_kind == "relationship":
        return EntityRelationship, "project_branch_id"
    try:
        model = _SCOPED_MODELS.get(resource_kind) or model_for(resource_kind)
    except (KeyError, ValueError) as exc:
        raise ValueError(f"unsupported branch resource kind {resource_kind!r}") from exc
    if hasattr(model, "project_branch_id"):
        return model, "project_branch_id"
    raise ValueError(f"{resource_kind!r} is not a branch-scoped resource")


def resource_exists_on_main(
    session: Session,
    resource_kind: str,
    resource_id: uuid.UUID,
) -> bool:
    if resource_kind == "ontology_operation" and main_operation_type_exists(
        session, resource_id=resource_id
    ):
        return True
    try:
        model, scope_attribute = _resource_model_and_scope(resource_kind)
    except ValueError:
        return False
    return (
        session.exec(
            select(model.id)
            .where(
                col(model.id) == resource_id,
                main_owned_clause(getattr(model, scope_attribute)),
            )
            .execution_options(include_all_project_branches=True)
        ).first()
        is not None
    )


__all__ = ["promote_change", "resource_exists_on_main"]
