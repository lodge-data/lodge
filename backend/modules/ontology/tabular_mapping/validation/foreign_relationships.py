"""Checks for relationship mappings whose targets belong to another project.

See ``tabular_mapping.foreign_targets`` for what such a mapping means.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.cross_project import declared_foreign_projects
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    TARGET_PROJECT_KEY,
    ensure_target_project_in_tenant,
)
from backend.modules.ontology.tabular_mapping.validation.type_registry import entity_type_exists


def validate_foreign_shape(
    session: Session,
    *,
    datatable: DataTable,
    idx: int,
    rel_type: str,
    foreign: uuid.UUID,
) -> None:
    """A target in another project must share the tenant and match the declared type."""

    label = f"relationship_mappings[{idx}]"
    ensure_target_project_in_tenant(
        session,
        source_project_id=datatable.project_id,
        target_project_id=foreign,
        label=f"{label}.{TARGET_PROJECT_KEY}",
    )
    declared = declared_foreign_projects(session, datatable.project_id, rel_type)
    if declared is None or declared[1] != foreign:
        raise MappingValidationError(
            f"{label}: relationship type {rel_type!r} does not declare project {foreign} as the "
            "project of its target entity type. Declare it on the relationship type first."
        )


def validate_foreign_target_type(
    session: Session,
    *,
    rel: dict[str, Any],
    idx: int,
    tenant_id: uuid.UUID | None,
    target_project_id: uuid.UUID,
    target_mapping: Any,
) -> None:
    """The target entity type must exist in the project that owns the targets."""

    entity_type = (
        str((target_mapping.mapping_config or {}).get("entity_type") or "")
        if target_mapping is not None
        else str(rel.get("target_entity_type") or "")
    ).strip()
    if not entity_type:
        raise MappingValidationError(
            f"relationship_mappings[{idx}] targets another project, so it must name the "
            "target entity type (target_entity_type) or a target mapping."
        )
    if not entity_type_exists(
        session, project_id=target_project_id, tenant_id=tenant_id, name=entity_type
    ):
        raise MappingValidationError(
            f"relationship_mappings[{idx}]: entity type {entity_type!r} does not exist in "
            f"project {target_project_id}."
        )


__all__ = [
    "validate_foreign_shape",
    "validate_foreign_target_type",
]
