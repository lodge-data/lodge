"""Validation helpers for admin connector previews."""

from __future__ import annotations

from typing import Any

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlmodel import Session

from backend.api.admin_connector_preview.contracts import (
    PreviewRequest,
    ValidationIssue,
    ValidationReport,
)
from backend.models.connectors.configs import ConnectorConfig


def _run_validation(
    source_cls: type, session: Session, body: PreviewRequest, *, actor_id: str | None = None
) -> ValidationReport:
    """Instantiate the Source to surface __init__ config errors."""
    creds: dict[str, Any] = {}
    if body.connector_id is not None:
        existing = session.get(ConnectorConfig, body.connector_id)
        if existing is not None and existing.project_id != body.project_id:
            raise HTTPException(status_code=404, detail="Connector not found")
        if existing is not None and existing.credentials_encrypted:
            try:
                from backend.core.connectors.security.accounts import load_connector_credentials

                creds = load_connector_credentials(
                    session, existing, actor_id=actor_id, config=body.config_json
                )
            except InvalidToken:
                creds = {}
    try:
        source_cls(credentials=creds, config=body.config_json)
    except ValueError as exc:
        message = str(exc)
        if body.connector_id is None and message.startswith("credentials."):
            return ValidationReport(ok=True, warnings=[ValidationIssue(message=message)])
        return ValidationReport(ok=False, errors=[ValidationIssue(message=str(exc))])
    return ValidationReport(ok=True)
