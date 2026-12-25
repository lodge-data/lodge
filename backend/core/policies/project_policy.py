"""Central project-policy enforcement registry.

This module is the front door for project-scoped compliance checks. It is not
an event system; callers still perform their normal operation and emit their
normal DomainEvents. The policy helper answers the earlier question: may this
operation proceed, and does the operation require a compliance side effect such
as FERPA disclosure logging?
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import ValidationError
from sqlmodel import Session


class ProjectPolicyOperation(StrEnum):
    EXPORT_CONTROLS_CHECK = "compat.export_controls_check"
    IRB_ACTIVE_CHECK = "compat.irb_active_check"
    ASSET_READ_CONTENT = "asset.read_content"
    ASSET_READ_METADATA = "asset.read_metadata"
    ASSET_WRITE_CONTENT = "asset.write_content"
    ASSET_MATERIALIZE = "asset.materialize"
    ASSET_PUBLIC_RELEASE = "asset.public_release"
    WORKSPACE_SYNC = "workspace.sync"
    REALTIME_READ = "realtime.read"
    REALTIME_WRITE = "realtime.write"
    TRANSFORM_READ = "transform.read"
    TRANSFORM_WRITE = "transform.write"
    PUBLICATION_READ = "publication.read"
    PUBLICATION_WRITE = "publication.write"


@dataclass(frozen=True)
class ProjectPolicySpec:
    operation: ProjectPolicyOperation
    export_controls: bool = False
    irb_active: bool = False
    public_release: bool = False
    ferpa_disclosure: bool = False


PROJECT_POLICY_REGISTRY: dict[ProjectPolicyOperation, ProjectPolicySpec] = {
    ProjectPolicyOperation.EXPORT_CONTROLS_CHECK: ProjectPolicySpec(
        ProjectPolicyOperation.EXPORT_CONTROLS_CHECK,
        export_controls=True,
    ),
    ProjectPolicyOperation.IRB_ACTIVE_CHECK: ProjectPolicySpec(
        ProjectPolicyOperation.IRB_ACTIVE_CHECK,
        irb_active=True,
    ),
    ProjectPolicyOperation.ASSET_READ_CONTENT: ProjectPolicySpec(
        ProjectPolicyOperation.ASSET_READ_CONTENT,
        export_controls=True,
        ferpa_disclosure=True,
    ),
    ProjectPolicyOperation.ASSET_READ_METADATA: ProjectPolicySpec(
        ProjectPolicyOperation.ASSET_READ_METADATA,
        export_controls=True,
    ),
    ProjectPolicyOperation.ASSET_WRITE_CONTENT: ProjectPolicySpec(
        ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        export_controls=True,
        irb_active=True,
    ),
    ProjectPolicyOperation.ASSET_MATERIALIZE: ProjectPolicySpec(
        ProjectPolicyOperation.ASSET_MATERIALIZE,
        export_controls=True,
        irb_active=True,
    ),
    ProjectPolicyOperation.ASSET_PUBLIC_RELEASE: ProjectPolicySpec(
        ProjectPolicyOperation.ASSET_PUBLIC_RELEASE,
        public_release=True,
    ),
    ProjectPolicyOperation.WORKSPACE_SYNC: ProjectPolicySpec(
        ProjectPolicyOperation.WORKSPACE_SYNC,
        export_controls=True,
        irb_active=True,
    ),
    ProjectPolicyOperation.REALTIME_READ: ProjectPolicySpec(
        ProjectPolicyOperation.REALTIME_READ,
        export_controls=True,
    ),
    ProjectPolicyOperation.REALTIME_WRITE: ProjectPolicySpec(
        ProjectPolicyOperation.REALTIME_WRITE,
        export_controls=True,
        irb_active=True,
    ),
    ProjectPolicyOperation.TRANSFORM_READ: ProjectPolicySpec(
        ProjectPolicyOperation.TRANSFORM_READ,
        export_controls=True,
    ),
    ProjectPolicyOperation.TRANSFORM_WRITE: ProjectPolicySpec(
        ProjectPolicyOperation.TRANSFORM_WRITE,
        export_controls=True,
        irb_active=True,
    ),
    ProjectPolicyOperation.PUBLICATION_READ: ProjectPolicySpec(
        ProjectPolicyOperation.PUBLICATION_READ,
        export_controls=True,
    ),
    ProjectPolicyOperation.PUBLICATION_WRITE: ProjectPolicySpec(
        ProjectPolicyOperation.PUBLICATION_WRITE,
        export_controls=True,
        irb_active=True,
    ),
}


class ProjectPolicyError(Exception):
    """Raised when a project-policy gate blocks an operation."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def _actor_uuid(actor: Any = None, actor_id: uuid.UUID | None = None) -> uuid.UUID | None:
    if actor_id is not None:
        return actor_id
    if actor is None:
        return None

    from backend.core.auth.base import AuthUser

    value = actor.user_id if isinstance(actor, AuthUser) else actor
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _enforce_export_controls(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    actor: Any = None,
    actor_id: uuid.UUID | None = None,
) -> None:
    from backend.core.auth.base import AuthUser
    from backend.core.auth.viewer_principal import is_app_viewer
    from backend.modules.compliance.export_controls import (
        ExportControlsError,
        assert_export_controls_cleared,
    )

    if project_id is None:
        raise ProjectPolicyError(
            "project_required",
            "Project policy requires project_id",
        )
    if isinstance(actor, AuthUser) and actor.is_admin:
        return
    if is_app_viewer(actor):
        # A viewer of a published app is cleared only where public release is
        # allowed at all: no FERPA flag and no restricted export classification.
        _enforce_project_public_release(session, project_id=project_id)
        return
    user_uuid = _actor_uuid(actor, actor_id)
    if user_uuid is None:
        raise ProjectPolicyError(
            "export_controls",
            "Access denied by export controls",
        )

    try:
        assert_export_controls_cleared(session, project_id, user_uuid)
    except ExportControlsError as exc:
        raise ProjectPolicyError("export_controls", str(exc)) from exc


def _enforce_irb_active(session: Session, *, project_id: uuid.UUID | None) -> None:
    from backend.modules.compliance.irb import (
        IrbMetadataError,
        assert_protocol_active,
    )

    if project_id is None:
        raise ProjectPolicyError(
            "project_required",
            "Project policy requires project_id",
        )
    try:
        assert_protocol_active(session, project_id)
    except IrbMetadataError as exc:
        raise ProjectPolicyError("irb", str(exc)) from exc
    except ValidationError as exc:
        raise ProjectPolicyError(
            "irb",
            "IRB metadata for this project is malformed; contact an admin",
        ) from exc


def _enforce_project_public_release(session: Session, *, project_id: uuid.UUID) -> None:
    from backend.modules.compliance.policy import (
        PublicReleaseForbiddenError,
        assert_project_publicly_releasable,
    )

    try:
        assert_project_publicly_releasable(session, project_id)
    except PublicReleaseForbiddenError as exc:
        raise ProjectPolicyError(exc.reason, str(exc)) from exc


def _enforce_public_release(
    session: Session,
    *,
    asset_kind: str | None,
    asset_id: uuid.UUID | None,
) -> None:
    if asset_kind is None or asset_id is None:
        raise ProjectPolicyError(
            "public_release",
            "Public release policy requires asset_kind and asset_id",
        )
    from backend.modules.compliance.policy import (
        PublicReleaseForbiddenError,
        assert_asset_publicly_releasable,
    )

    try:
        assert_asset_publicly_releasable(session, asset_kind, asset_id)
    except PublicReleaseForbiddenError as exc:
        raise ProjectPolicyError(exc.reason, str(exc)) from exc


def enforce_project_policy(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    operation: ProjectPolicyOperation | str,
    actor: Any = None,
    actor_id: uuid.UUID | None = None,
    asset_kind: str | None = None,
    asset_id: uuid.UUID | None = None,
    disclosure_asset_type: str | None = None,
    disclosure_details: dict[str, Any] | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> None:
    """Apply the registered policy for one project-scoped operation."""
    try:
        normalized = ProjectPolicyOperation(operation)
    except ValueError as exc:
        raise ProjectPolicyError(
            "unknown_operation",
            f"Unknown policy operation: {operation}",
        ) from exc
    spec = PROJECT_POLICY_REGISTRY[normalized]

    if spec.public_release:
        _enforce_public_release(session, asset_kind=asset_kind, asset_id=asset_id)
    if spec.export_controls:
        _enforce_export_controls(
            session,
            project_id=project_id,
            actor=actor,
            actor_id=actor_id,
        )
    if spec.irb_active:
        _enforce_irb_active(session, project_id=project_id)
    if spec.ferpa_disclosure:
        if project_id is None:
            raise ProjectPolicyError(
                "project_required",
                "Project policy requires project_id",
            )
        from backend.modules.compliance.ferpa import record_disclosure

        record_disclosure(
            session=session,
            project_id=project_id,
            actor=actor,
            user_id=_actor_uuid(actor, actor_id),
            asset_type=disclosure_asset_type or asset_kind or normalized.value,
            asset_id=asset_id,
            details=disclosure_details,
            ip_address=ip_address,
            user_agent=user_agent,
        )


__all__ = [
    "PROJECT_POLICY_REGISTRY",
    "ProjectPolicyError",
    "ProjectPolicyOperation",
    "ProjectPolicySpec",
    "enforce_project_policy",
]
