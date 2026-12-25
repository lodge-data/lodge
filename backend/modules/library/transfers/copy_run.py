"""Resume each content copy under the initiating viewer and one atomic result receipt."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.db.session import get_session
from backend.core.middleware.library_context import library_folder_scope
from backend.models.assets.folders import AssetFolder
from backend.modules.assets import AssetKind
from backend.modules.library import operations
from backend.modules.library.authorization import authorize_call
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import project_admission, source_or_404
from backend.modules.library.transfers.configuration import FIELDS
from backend.modules.library.transfers.control import PlannedEntry, TransferControl
from backend.modules.library.transfers.copy_configuration import clone_configuration
from backend.modules.library.transfers.copy_datatable import clone_datatable
from backend.modules.library.transfers.copy_document import clone_document
from backend.modules.library.transfers.copy_document_workspace import clone_document_workspace
from backend.modules.library.transfers.copy_file import clone_file
from backend.modules.library.transfers.copy_spreadsheet import clone_spreadsheet
from backend.modules.library.transfers.copy_video import clone_video
from backend.modules.object_storage.read_bindings import viewer_binding_scope
from backend.modules.object_storage.tenant_scoped import project_storage_scope


def _clone(
    session: Session,
    project_id: uuid.UUID,
    user: AuthUser,
    entry: PlannedEntry,
    destination: uuid.UUID,
    control: TransferControl,
) -> tuple[ItemRef, frozenset[uuid.UUID]]:
    source = source_or_404(
        session, project_id, user, ItemRef(entry.source_type, entry.source_id), copy=True
    )
    if entry.source_type in {"folder", "shortcut"}:
        # A copy job waits out a running data load instead of failing busy.
        operations.wait_for_project_library(session, project_id)
    if entry.source_type == "folder":
        target_id = operations.create_folder(
            session, project_id, destination, source.name, actor=user
        )
        return ItemRef("folder", target_id), frozenset()
    if entry.source_type == "shortcut":
        # Shortcuts retain their target rather than cloning the target's content.
        # The structural receiver validates both live target and destination.
        target_id = operations.create_shortcut(
            session,
            project_id,
            destination,
            source.target_kind,
            source.target_id,
            source.name_override,
            actor=user,
        )
        return ItemRef("shortcut", target_id), frozenset()
    kind = AssetKind(entry.source_type)
    target: Any
    with library_folder_scope(destination):
        if kind == AssetKind.FILE:
            target, labels = clone_file(
                session, project_id, entry.source_id, user, control.job_id, control.poll
            )
        elif kind == AssetKind.DOCUMENT:
            target, labels = clone_document(
                session, project_id, entry.source_id, user, control.job_id, control.poll
            )
        elif kind == AssetKind.DOCUMENT_WORKSPACE:
            target, labels = clone_document_workspace(
                session, project_id, entry.source_id, user, control.job_id, control.poll
            )
        elif kind == AssetKind.DATATABLE:
            target, labels = clone_datatable(
                session, project_id, entry.source_id, user, control.job_id, control.poll
            )
        elif kind == AssetKind.SPREADSHEET_WORKSPACE:
            target, labels = clone_spreadsheet(
                session, project_id, entry.source_id, user, control.job_id, control.poll
            )
        elif kind in (AssetKind.VIDEO, AssetKind.VIDEO_WORKSPACE):
            target, labels = clone_video(
                session,
                project_id,
                entry.source_id,
                kind,
                user,
                control.job_id,
                control.lease,
                control.poll,
            )
        elif kind in FIELDS:
            target, labels = clone_configuration(
                session, project_id, entry.source_id, kind, user, control.job_id, control.poll
            )
        else:
            raise HTTPException(422, "This item's content copy is unavailable")
    return ItemRef(kind.value, target.id), labels


def _copy_entry(
    session: Session,
    project_id: uuid.UUID,
    user: AuthUser,
    entry: PlannedEntry,
    destination: uuid.UUID,
    control: TransferControl,
) -> ItemRef:
    """Commit target, retained requirements, provenance and progress together."""
    project_admission(session, project_id, user, copy=True)
    folder = session.get(AssetFolder, destination)
    if (
        folder is None
        or folder.project_id != project_id
        or folder.trashed_at is not None
        or folder.purged_at is not None
    ):
        raise HTTPException(404, "Destination folder is unavailable")
    target, labels = _clone(session, project_id, user, entry, destination, control)
    control.checkpoint()
    params = {
        "project": project_id,
        "job": control.job_id,
        "lease": control.lease,
        "source": json.dumps(
            {
                "type": entry.source_type,
                "id": str(entry.source_id),
                "tuple_ids": sorted(map(str, labels)),
            }
        ),
        "target": json.dumps(target.as_json()),
    }
    authorize_call(session, user, "transfer_record", params)
    session.execute(
        text(
            "SELECT lodge_library_transfer_record(:project,:job,:lease,"
            "CAST(:source AS jsonb),CAST(:target AS jsonb))"
        ),
        params,
    )
    session.commit()
    return target


def copy_entry(
    session: Session,
    project_id: uuid.UUID,
    user: AuthUser,
    entry: PlannedEntry,
    destination: uuid.UUID,
    control: TransferControl,
) -> ItemRef:
    # The final receipt statement must also stamp this folder: COMMIT invokes
    # deferred placement triggers without another SQLAlchemy cursor event.
    with library_folder_scope(destination):
        return _copy_entry(session, project_id, user, entry, destination, control)


def run_copy(
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    request: dict[str, Any],
    control: TransferControl,
) -> None:
    destination = uuid.UUID(request["destination_id"])
    while (entry := control.next_entry()) is not None:
        control.checkpoint(label="Copying")
        target_parent = control.copied_parent(entry, destination)
        # Reconstruct live credential/identity/capabilities for every item, so
        # suspension or a narrower API key takes effect during long copies.
        with (
            viewer_binding_scope(request["binding"]) as user,
            project_storage_scope(tenant_id, project_id),
        ):
            with get_session() as session:
                copy_entry(session, project_id, user, entry, target_parent, control)
