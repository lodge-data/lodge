from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.wopi import mint_session_token
from backend.models.access.users import User
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.modules.object_storage import get_object_storage

BLOB_ETAG = "etag-fixture-v1"
DOCX_BYTES_FIXTURE = b"PK\x03\x04fake-docx-fixture-bytes"


def seed_workspace(
    db_session: Session,
    project: Project,
    *,
    with_blob: bool = True,
) -> DocumentWorkspace:
    """Build a workspace with, by default, a real docx blob in object storage."""
    workspace = DocumentWorkspace(
        id=uuid.uuid4(),
        project_id=project.id,
        name="WOPI fixture",
        materialized_text="",
        legacy_blocknote_json={},
        settings_json={},
    )
    if with_blob:
        workspace.blob_key = f"document-workspaces/{workspace.id}/v{BLOB_ETAG}.docx"
        workspace.blob_etag = BLOB_ETAG
        workspace.format = "docx"
        workspace.size_bytes = len(DOCX_BYTES_FIXTURE)
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    if with_blob:
        get_object_storage().put(
            workspace.blob_key,  # type: ignore[arg-type]
            DOCX_BYTES_FIXTURE,
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    return workspace


def mint(workspace: DocumentWorkspace, user: User, mode: str = "write") -> str:
    return mint_session_token(
        user_id=uuid.UUID(user.id) if isinstance(user.id, str) else user.id,
        project_id=workspace.project_id,
        workspace_id=workspace.id,
        mode=mode,  # type: ignore[arg-type]
        user_friendly_name=user.email or "tester",
    )
