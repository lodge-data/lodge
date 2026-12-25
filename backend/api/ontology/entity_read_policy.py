"""Compliance boundary for content-bearing ontology entity reads."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from typing import Any

from fastapi import HTTPException, Request
from sqlmodel import Session

from backend.api.deps import (
    ProjectPolicyOperation,
    record_project_disclosure,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.operation_gate import (
    OperationRefused,
    require_operation,
)
from backend.modules.permissions.data_access.rules import AccessOperation

#: Statuses that mean the caller may not read a thing (or it is gone), as
#: opposed to a read that failed.
REFUSED_STATUSES = frozenset({401, 403, 404, 410})


def enforce_entity_content_read(
    session: Session,
    project_id: uuid.UUID,
    user: AuthUser,
    asset_kind: str | None = None,
    asset_id: uuid.UUID | None = None,
) -> None:
    verify_project_export_controls(
        session,
        project_id,
        user,
        operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        asset_kind=asset_kind,
        asset_id=asset_id,
    )


def record_entity_content_disclosure(
    session: Session,
    request: Request,
    project_id: uuid.UUID,
    user: AuthUser,
    asset_type: str,
    asset_id: uuid.UUID,
    details: dict[str, Any],
) -> None:
    record_project_disclosure(
        session=session,
        project_id=project_id,
        actor=user,
        asset_type=asset_type,
        asset_id=asset_id,
        details=details,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
    )


def record_entity_content_disclosures(
    session: Session,
    request: Request,
    user: AuthUser,
    shown_by_project: Mapping[uuid.UUID, int],
    surface: str,
) -> None:
    """Record one entity content disclosure per project that showed records.

    For reads that answer across projects (a derived value's inputs, say):
    each project with records shown gets its own request-attributed
    disclosure, naming how many it showed and where.
    """

    for project_id, count in shown_by_project.items():
        if count:
            record_project_disclosure(
                session=session,
                project_id=project_id,
                actor=user,
                asset_type="ontology_entities",
                asset_id=project_id,
                details={"entity_count": count, "surface": surface},
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )


def enforce_object_operation(
    session: Session,
    target: Any,
    *,
    target_kind: str,
    operation: AccessOperation,
    properties: Collection[str] | None = (),
    not_found_detail: str,
) -> None:
    """Require the explicitly requested operation on an already-read target.

    ``target`` was loaded on the caller's governed connection, so row-level
    security has already decided it is readable. Property restrictions affect
    only the selected values (``()``: the whole record, ``None``: every field).
    A whole-record operation restriction always applies, including while its
    rule is pending. Refusal preserves the same missing-record response as the
    read, and names no requirement or value.
    """
    try:
        require_operation(
            session,
            target.project_id,
            AssetKind(target_kind),
            target.id,
            operation,
            properties=properties,
        )
    except OperationRefused as exc:
        raise HTTPException(status_code=404, detail=not_found_detail) from exc


__all__ = [
    "REFUSED_STATUSES",
    "enforce_entity_content_read",
    "enforce_object_operation",
    "record_entity_content_disclosure",
    "record_entity_content_disclosures",
]
