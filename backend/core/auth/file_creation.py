"""New-file creation authority without editing existing shared content."""

import uuid

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.authz.resolver import ProjectAuthz, resolve_project_authz


def verify_file_creation(session: Session, project_id: uuid.UUID, user: AuthUser) -> ProjectAuthz:
    """Preserve existing content writers while admitting a narrower upload role."""
    authority = resolve_project_authz(session, project_id, user)
    if authority is None:
        raise HTTPException(404, "Project not found")
    if authority.can("asset.upload"):
        verify_project_access(session, project_id, user, capability="asset.upload")
    else:
        verify_project_access(session, project_id, user, capability="asset.write.content")
    return authority
