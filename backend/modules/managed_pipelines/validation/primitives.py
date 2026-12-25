"""Shared scope, reference, and configuration checks for pipeline validation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Optional

from sqlmodel import Session

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage.access import load_project_ids
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError


@dataclass(frozen=True)
class ConfigShape:
    required: frozenset[str]
    optional: frozenset[str] = frozenset()

    @property
    def allowed(self) -> frozenset[str]:
        return self.required | self.optional


def tenant_matches(row_tenant_id: Optional[uuid.UUID], project: Project) -> bool:
    return row_tenant_id == project.tenant_id


def coerce_uuid(value: Any, field_name: str) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError(f"{field_name} must be a UUID") from exc


def require_project_asset_ref(
    session: Session,
    *,
    asset_kind: str,
    asset_id: uuid.UUID,
    project: Project,
) -> None:
    try:
        kind = AssetKind(asset_kind)
    except ValueError:
        return
    project_id = load_project_ids(session, [(kind, asset_id)]).get((kind, asset_id))
    if project_id != project.id:
        raise ManagedPipelineValidationError("asset_id belongs to a different project")


def require_project_row(
    session: Session,
    model: type,
    row_id: uuid.UUID,
    project: Project,
    field_name: str,
) -> Any:
    row = visible_scoped_row_or_none(session, model, row_id)
    if row is None:
        raise ManagedPipelineValidationError(f"{field_name} references a missing row")
    if getattr(row, "project_id", None) != project.id or not tenant_matches(
        getattr(row, "tenant_id", None), project
    ):
        raise ManagedPipelineValidationError(f"{field_name} belongs to a different project")
    return row


def require_tenant_row(
    session: Session,
    model: type,
    row_id: uuid.UUID,
    project: Project,
    field_name: str,
) -> Any:
    row = visible_scoped_row_or_none(session, model, row_id)
    if row is None:
        raise ManagedPipelineValidationError(f"{field_name} references a missing row")
    if not tenant_matches(getattr(row, "tenant_id", None), project):
        raise ManagedPipelineValidationError(f"{field_name} belongs to a different tenant")
    return row


def validate_config_shape(
    *,
    label: str,
    config: dict[str, Any],
    shape: ConfigShape,
) -> None:
    missing = sorted(key for key in shape.required if key not in config)
    if missing:
        raise ManagedPipelineValidationError(f"{label} missing required config keys: {missing}")
    extra = sorted(set(config) - shape.allowed)
    if extra:
        raise ManagedPipelineValidationError(f"{label} has unsupported config keys: {extra}")


