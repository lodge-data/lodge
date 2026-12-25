"""Revalidate content and domain authority at admission and during every transfer."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.asset_capability import verify_asset_capability, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.authz.tenant_capabilities import has_tenant_capability
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.models.assets.folders import AssetFolder, AssetShortcut
from backend.modules.assets import AssetKind, model_for
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.capabilities import refusal

# Kinds whose complete archive has its own reader: a virtual workspace, a private
# session, or execution evidence admitted through operation subjects.
COMPLETE_TABLE_REFUSED = "This table's complete transfer needs access to every row and column"
ARCHIVE_READER_KINDS = frozenset(
    {AssetKind.MODEL_STUDIO, AssetKind.CONVERSATION, AssetKind.ONTOLOGY_OPERATION}
)
_DOMAIN = {
    AssetKind.ENTITY: ("ontology.data.read", "asset.write.content", None),
    AssetKind.RELATIONSHIP: ("ontology.data.read", "asset.write.content", None),
    AssetKind.MODEL: ("model.read", "model.write", None),
    AssetKind.TRANSFORM: ("asset.read.content", "transform.write", None),
    AssetKind.CONNECTOR: ("connector.read", "asset.write.content", None),
    AssetKind.WORKFLOW_AUTOMATION: (
        "pipeline.read",
        "asset.write.content",
        "tenant.pipeline.manage",
    ),
    AssetKind.TABULAR_ONTOLOGY_MAPPING: (
        "ontology.build.read",
        "asset.write.content",
        "tenant.ontology.manage",
    ),
    AssetKind.NETWORK_GRAPH_PROJECTION: (
        "ontology.build.read",
        "asset.write.content",
        "tenant.ontology.manage",
    ),
    AssetKind.CONVERSATION: ("agent.use", "agent.use", None),
}


def project_admission(session: Session, project_id: uuid.UUID, user: AuthUser, *, copy: bool):
    project = verify_project_access(session, project_id, user, capability="asset.read.content")
    verify_project_export_controls(
        session,
        project_id,
        user=user,
        operation=(
            ProjectPolicyOperation.ASSET_WRITE_CONTENT
            if copy
            else ProjectPolicyOperation.ASSET_READ_CONTENT
        ),
    )
    if copy:
        verify_project_capability(session, project_id, user, "asset.write.content")
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
    return project


def source_or_404(
    session: Session, project_id: uuid.UUID, user: AuthUser, source: ItemRef, *, copy: bool
) -> Any:
    if source.type in ("folder", "shortcut"):
        model = AssetFolder if source.type == "folder" else AssetShortcut
        row: Any = session.get(model, source.id)
        if (
            row is None
            or row.project_id != project_id
            or row.trashed_at is not None
            or getattr(row, "purged_at", None) is not None
        ):
            raise HTTPException(404, "Item not found")
        if source.type == "folder" and row.parent_id is None:
            raise HTTPException(422, "Select the Library's contents instead of its root")
        return row
    refused = refusal(source.type, "copy" if copy else "download")
    if refused is not None:
        raise HTTPException(422, refused)
    kind = AssetKind(source.type)
    if copy and kind == AssetKind.MODEL and user.principal_kind != "user":
        raise HTTPException(422, "Creating a model requires a user")
    if kind in ARCHIVE_READER_KINDS:
        from backend.modules.library.transfers.archive_access import ArchiveAccess

        return ArchiveAccess(session, project_id, user).load(kind, source.id)
    row = visible_scoped_row_or_none(session, model_for(kind), source.id)
    if row is None or getattr(row, "project_id", None) != project_id:
        raise HTTPException(404, "Item not found")
    read, write, tenant_capability = _DOMAIN.get(
        kind, ("asset.read.content", "asset.write.content", None)
    )
    verify_asset_capability(
        session,
        project_id=project_id,
        asset_kind=kind,
        asset_id=source.id,
        user=user,
        required_capability=read,
    )
    if kind in (AssetKind.ENTITY, AssetKind.RELATIONSHIP):
        verify_project_capability(session, project_id, user, "ontology.data.read")
        require_complete_record(session, project_id, kind, row.id)
    if copy:
        verify_project_capability(session, project_id, user, write)
        from backend.modules.permissions.data_access.operation_requirements import (
            assert_complete_operations,
        )

        assert_complete_operations(session, project_id, kind, source.id)
        if tenant_capability:
            from backend.models.projects.projects import Project

            project = session.get(Project, project_id)
            if project is None or not has_tenant_capability(
                user, tenant_capability, tenant_id=project.tenant_id
            ):
                raise HTTPException(403, "You cannot create this kind of item")
    if kind == AssetKind.CONVERSATION and str(row.user_id) != user.user_id:
        raise HTTPException(404, "Item not found")
    if kind == AssetKind.PUBLISHED_DATASET:
        from backend.api.publications.helpers import require_publication_visible

        require_publication_visible(row, user)
    if kind == AssetKind.WEB_CORPUS:
        from backend.core.auth.system_admin import is_system_admin_request
        from backend.core.enterprise_hooks import (
            assert_foundry_operator as require_foundry_operator,
        )

        if not is_system_admin_request(user):
            raise HTTPException(403, "Only a system administrator can copy a web corpus")
        require_foundry_operator(user)
    return row


def evidence(
    session: Session, project_id: uuid.UUID, source: ItemRef, *, export: bool
) -> frozenset[uuid.UUID]:
    from backend.modules.permissions.data_access.operation_requirements import (
        admitted_tuple_evidence,
    )

    if source.type == AssetKind.MODEL_STUDIO.value:
        # The virtual workspace is the project itself and has no asset tuple;
        # every model it contains is admitted and captured individually.
        return frozenset()
    return admitted_tuple_evidence(
        session, project_id, AssetKind(source.type), source.id, "export" if export else "read"
    )


def assert_transfer_format(source: ItemRef, row: Any, *, copy: bool) -> None:
    """Reject unsupported complete formats before creating any partial result."""
    refused = refusal(source.type, "copy" if copy else "download")
    if refused is not None:
        raise HTTPException(422, refused)
    if source.type == AssetKind.SPREADSHEET_WORKSPACE.value:
        spreadsheet_binding(row)


def spreadsheet_binding(row: Any) -> ItemRef | None:
    """The governed source a workbook is bound to, or None for a standalone workbook.

    A bound workbook keeps referencing its source. A binding whose source was
    deleted, or server binding metadata on a standalone workbook, has no
    complete defined content and refuses the transfer.
    """
    custom = row.state_json.get("custom")
    reserved = isinstance(custom, dict) and custom.get("lodge") is not None
    if row.data_source_kind == "blank":
        if row.data_source_id is None and row.source_document_id is None and not reserved:
            return None
    elif row.data_source_kind == "datatable":
        if row.data_source_id is not None and row.source_document_id is None:
            return ItemRef(AssetKind.DATATABLE.value, row.data_source_id)
    elif row.data_source_kind == "document":
        if row.source_document_id is not None and row.data_source_id is None:
            return ItemRef(AssetKind.DOCUMENT.value, row.source_document_id)
    raise HTTPException(409, "The workbook's bound source no longer exists")


def assert_complete_columns(session: Session, source: ItemRef, row: Any, *, copy: bool) -> None:
    """Refuse at admission a table transfer whose columns the viewer cannot all read.

    Rows can only be proven complete by reading them, which the transfer worker
    does before it publishes anything.
    """
    table_id: uuid.UUID | None = None
    if source.type == AssetKind.DATATABLE.value:
        table_id = row.id
    elif source.type == AssetKind.SPREADSHEET_WORKSPACE.value and not copy:
        bound = spreadsheet_binding(row)
        if bound is not None and bound.type == AssetKind.DATATABLE.value:
            table_id = bound.id
    if table_id is None:
        return
    from backend.core.tables.access.governor import ReadGovernor
    from backend.models.tables.data_tables import DataTable

    table = visible_scoped_row_or_none(session, DataTable, table_id)
    if table is None:
        raise HTTPException(404, "Item not found")
    try:
        hidden = ReadGovernor.for_table(session, table).hidden_columns
    except PermissionError as exc:
        raise HTTPException(404, "Item not found") from exc
    if hidden:
        raise HTTPException(403, COMPLETE_TABLE_REFUSED)


def require_complete_record(
    session: Session, project_id: uuid.UUID, kind: AssetKind, identity: uuid.UUID
) -> None:
    """The governed read found the record; every property requirement must also be met.

    A complete transfer is refused, never redacted, when any record or property
    requirement is not visible to the viewer.
    """
    from sqlalchemy.exc import DBAPIError

    from backend.modules.permissions.data_access.operation_requirements import (
        admitted_tuple_evidence,
    )

    try:
        with session.begin_nested():
            admitted_tuple_evidence(session, project_id, kind, identity, "read")
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) != "42501":
            raise
        raise HTTPException(404, "Item not found") from exc
