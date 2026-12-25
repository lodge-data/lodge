"""A live publication binding, then the viewer's access to its app.

The link resolves before a person can sign in. That bootstrap may answer only
whether the publication still belongs to a live Main app. It never returns the
app's data or access requirements. Admission then reads the workspace under the
actual viewer's RLS identity before serving a manifest, bundle, or data read.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.workspaces.app import AppWorkspace

if TYPE_CHECKING:
    from backend.modules.public_apps.service import PublicAppScope


def binding_is_live(session: Session, *, publication_id: uuid.UUID, token_hash: str) -> bool:
    return bool(
        session.execute(
            text("SELECT lodge_public_app_binding_is_live(:publication, :digest)"),
            {"publication": publication_id, "digest": token_hash},
        ).scalar_one()
    )


def workspace_is_visible(session: Session, scope: PublicAppScope) -> bool:
    """Call inside the viewer's read scope; row security decides visibility."""
    if scope.app_workspace_id is None:
        return True
    return (
        session.exec(
            select(AppWorkspace.id).where(
                col(AppWorkspace.id) == scope.app_workspace_id,
                col(AppWorkspace.project_id) == scope.project_id,
                col(AppWorkspace.tenant_id) == scope.tenant_id,
                col(AppWorkspace.archived_at).is_(None),
            )
        ).first()
        is not None
    )
