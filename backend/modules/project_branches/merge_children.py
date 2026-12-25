"""Promote branch-owned rows physically attached to a committed asset."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text, update
from sqlmodel import Session, col

from backend.core.middleware.principal_context import principal_scope
from backend.models.assets.glossary_terms import AssetGlossaryTerm
from backend.models.assets.sync_previews import ConnectorSyncPreview
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.stream_states import ConnectorStreamState
from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.term_relationships import TermRelationship
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.checkouts import DataTableCheckout
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile, DataTableStats
from backend.models.tables.transactions import DataTableTransaction
from backend.models.transforms.storage import Transform
from backend.models.transforms.tests import TransformTest
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_entities import NetworkWorkspaceEntity
from backend.models.workspaces.thumbnails import CAPTURE_KIND_BY_RESOURCE_KIND, WorkspaceThumbnail
from backend.modules.assets import resolve_table_to_kind
from backend.modules.project_branches.merge_authored import promote_workflow_functions
from backend.modules.project_branches.merge_model_versions import promote_model_versions
from backend.modules.project_branches.merge_operation_runs import (
    promote_operation_type_revisions,
)
from backend.modules.realtime.collab_fence import fence_collab_documents


def _promote_asset_versions(
    session: Session,
    *,
    branch_id: uuid.UUID,
    resource_kind: str,
    branch_resource_id: uuid.UUID,
    main_resource_id: uuid.UUID,
) -> None:
    """Append branch snapshots after Main's history without number collisions."""

    # Write Main's row first: snapshots lock the source row before the version
    # advisory lock, and taking them in the other order deadlocks with them.
    session.flush()
    session.execute(
        text("SELECT lodge_promote_asset_history(:kind, :source, :target, :branch)"),
        {
            "kind": resource_kind,
            "source": branch_resource_id,
            "target": main_resource_id,
            "branch": branch_id,
        },
    )


def promote_committed_asset_children(
    session: Session,
    *,
    branch_id: uuid.UUID,
    resource_kind: str,
    row: Any,
    branch_resource_id: uuid.UUID | None = None,
) -> None:
    """Move only the selected asset's child rows into Main."""

    child_specs: tuple[tuple[Any, Any], ...] = ()
    if isinstance(row, DataTable):
        child_specs = (
            (DataTableBranch, DataTableBranch.datatable_id),
            (DataTableCheckout, DataTableCheckout.datatable_id),
            (DataTableFile, DataTableFile.datatable_id),
            (DataTableStats, DataTableStats.datatable_id),
            (DataTableTransaction, DataTableTransaction.datatable_id),
        )
    elif isinstance(row, Document):
        child_specs = (
            (DocumentChunk, DocumentChunk.document_id),
            (DocumentElement, DocumentElement.document_id),
        )
    elif isinstance(row, ConnectorConfig):
        child_specs = (
            (ConnectorStreamState, ConnectorStreamState.connector_id),
            (ConnectorSyncPreview, ConnectorSyncPreview.connector_config_id),
        )
    elif isinstance(row, NetworkWorkspace):
        child_specs = ((NetworkWorkspaceEntity, NetworkWorkspaceEntity.workspace_id),)
    elif isinstance(row, Transform):
        child_specs = ((TransformTest, TransformTest.transform_id),)

    if isinstance(row, OntologyOperationTypeDefinition):
        promote_operation_type_revisions(session, branch_id=branch_id, operation_type_id=row.id)

    for child_model, parent_column in child_specs:
        session.exec(  # type: ignore[call-overload]
            update(child_model)
            .where(col(parent_column) == row.id)
            .where(col(child_model.project_branch_id) == branch_id)
            .values(project_branch_id=None)
        )

    capture_kind = CAPTURE_KIND_BY_RESOURCE_KIND.get(resource_kind)
    if capture_kind is not None:
        # The capture of a workspace promoted under its own id follows it to
        # Main. A working copy's capture shows a row that is not promoted, so
        # it stays behind; Main's own capture goes stale with the merge edit.
        session.exec(  # type: ignore[call-overload]
            update(WorkspaceThumbnail)
            .where(col(WorkspaceThumbnail.workspace_kind) == capture_kind)
            .where(col(WorkspaceThumbnail.workspace_id) == row.id)
            .where(col(WorkspaceThumbnail.project_branch_id) == branch_id)
            .values(project_branch_id=None)
        )

    # The merge wrote this content into Main's row without its editor: Main's
    # realtime cache of the row must not replay the content it replaced.
    fence_collab_documents(session, asset_kind=resource_kind, asset=row, owner=None)

    resource_id = branch_resource_id or row.id
    if isinstance(row, ModelAsset):
        # A merge a person started writes its inputs under their restored
        # authority (merge_input_write). Carrying model history is the branch
        # worker's own act, which the history guard admits only with no
        # principal, the same as a merge the worker started itself.
        with principal_scope(None):
            promote_model_versions(
                session, branch_id=branch_id, branch_model_id=resource_id, main_model_id=row.id
            )
    elif isinstance(row, ManagedPipelineDefinition):
        # Function nodes reference a function by id; one the branch created
        # must reach Main with the workflow that runs it.
        promote_workflow_functions(session, branch_id=branch_id, definition_id=row.id)
    content = resolve_table_to_kind(row.__tablename__)
    if content is not None:
        _promote_asset_versions(
            session,
            branch_id=branch_id,
            resource_kind=content.kind.value,
            branch_resource_id=resource_id,
            main_resource_id=row.id,
        )
    # Health, quality and bookmark children are promoted with the annotations,
    # by either id of the asset (merge_annotations).

    session.exec(  # type: ignore[call-overload]
        update(AssetGlossaryTerm)
        .where(col(AssetGlossaryTerm.asset_kind) == resource_kind)
        .where(col(AssetGlossaryTerm.asset_id) == resource_id)
        .where(col(AssetGlossaryTerm.project_branch_id) == branch_id)
        .values(asset_id=row.id, project_branch_id=None)
    )
    if isinstance(row, GlossaryTerm):
        session.exec(  # type: ignore[call-overload]
            update(AssetGlossaryTerm)
            .where(col(AssetGlossaryTerm.term_id) == row.id)
            .where(col(AssetGlossaryTerm.project_branch_id) == branch_id)
            .values(project_branch_id=None)
        )
        session.exec(  # type: ignore[call-overload]
            update(TermRelationship)
            .where(
                (col(TermRelationship.term_id) == row.id)
                | (col(TermRelationship.related_term_id) == row.id)
            )
            .where(col(TermRelationship.project_branch_id) == branch_id)
            .values(project_branch_id=None)
        )


__all__ = ["promote_committed_asset_children"]
