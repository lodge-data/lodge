"""Recheck the uploader and their credential before deferred file writes."""

import uuid
from datetime import datetime, timezone

from sqlmodel import Session

from backend.core.auth.confined_user import project_user_principal
from backend.core.auth.file_creation import verify_file_creation
from backend.core.policies.compliance_gates import (
    ProjectPolicyOperation,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.models.file_upload_sessions import FileUploadSession
from backend.models.projects.projects import Project
from backend.modules.api_keys.service_tokens import is_expired


def authorize_upload(session: Session, upload: FileUploadSession):
    person = session.get(User, upload.created_by)
    project = session.get(Project, upload.project_id)
    if person is None or not person.is_active or person.force_password_change or project is None:
        raise PermissionError("The uploader no longer has access")
    details = upload.finalization_context or {}
    key_id = details.get("api_key_id")
    if key_id:
        key = session.get(ApiKey, uuid.UUID(key_id))
        now = datetime.now(timezone.utc)
        if (
            key is None
            or key.user_id != person.id
            or key.revoked_at is not None
            or is_expired(key.expires_at, now=now)
            or (
                key.rotation_grace_until is not None
                and is_expired(key.rotation_grace_until, now=now)
            )
            or "write:documents" not in key.scopes
            or (key.project_ids is not None and str(project.id) not in key.project_ids)
        ):
            raise PermissionError("The upload credential is no longer authorized")
    user = project_user_principal(person, project)
    verify_file_creation(session, project.id, user)
    verify_project_irb_active(
        session, project.id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    verify_project_export_controls(
        session, project.id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
    )
    return user
