"""HTTP compatibility wrappers for centralized project-policy enforcement."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlmodel import Session

from backend.core.policies.project_policy import (
    ProjectPolicyError,
    ProjectPolicyOperation,
    enforce_project_policy,
)


def _raise_403(exc: ProjectPolicyError) -> None:
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=str(exc),
    ) from exc


def verify_project_irb_active(
    session: Session,
    project_id: uuid.UUID,
    *,
    operation: ProjectPolicyOperation,
) -> None:
    """Raise 403 if the project's IRB protocol is inactive or malformed."""
    _ = operation
    try:
        enforce_project_policy(
            session,
            project_id=project_id,
            operation=ProjectPolicyOperation.IRB_ACTIVE_CHECK,
        )
    except ProjectPolicyError as exc:
        _raise_403(exc)


def verify_project_export_controls(
    session: Session,
    project_id: uuid.UUID,
    user: Any,
    *,
    operation: ProjectPolicyOperation,
    asset_kind: str | None = None,
    asset_id: uuid.UUID | None = None,
) -> None:
    """Raise 403 if export controls block the caller for this project."""
    try:
        enforce_project_policy(
            session,
            project_id=project_id,
            operation=operation,
            actor=user,
            asset_kind=asset_kind,
            asset_id=asset_id,
        )
    except ProjectPolicyError as exc:
        _raise_403(exc)


def verify_document_consent_active(
    session: Session,
    document_id: uuid.UUID,
) -> None:
    """Raise 403 if any consent row for the document is revoked."""
    from backend.modules.compliance.consent import has_any_revoked_consent

    if has_any_revoked_consent(session, document_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Document access revoked by consent withdrawal",
        )


def record_project_disclosure(
    session: Session,
    *,
    project_id: uuid.UUID,
    actor: Any = None,
    user_id: uuid.UUID | None = None,
    asset_type: str,
    asset_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    operation: ProjectPolicyOperation,
) -> None:
    """Record FERPA disclosure through the central policy helper."""
    try:
        enforce_project_policy(
            session,
            project_id=project_id,
            operation=operation,
            actor=actor,
            actor_id=user_id,
            asset_kind=asset_type,
            asset_id=asset_id,
            disclosure_asset_type=asset_type,
            disclosure_details=details,
            ip_address=ip_address,
            user_agent=user_agent,
        )
    except ProjectPolicyError as exc:
        _raise_403(exc)


__all__ = [
    "ProjectPolicyOperation",
    "record_project_disclosure",
    "verify_project_export_controls",
    "verify_project_irb_active",
]
