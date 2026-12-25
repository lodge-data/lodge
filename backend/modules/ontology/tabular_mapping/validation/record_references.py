"""Validation for identifier entries whose source cells hold record ids.

See ``tabular_mapping.identifier_relationships``. The referenced records' type
must exist in their project, which is the mapping's own or another project of
the same tenant. The writer's read access to another project is checked with
the other cross-project reads (``foreign_targets.require_readable_foreign_targets``).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.owner_scope import owner_main_scope
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.foreign_targets import (
    ensure_target_project_in_tenant,
)
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    SOURCE_RECORD_PROJECT_KEY,
    SOURCE_RECORD_TYPE_KEY,
    source_record_project,
)
from backend.modules.ontology.tabular_mapping.validation.type_registry import entity_type_exists


def validated_source_records(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    rel: dict[str, Any],
    label: str,
) -> dict[str, Any]:
    """The entry's source-record keys, normalized; empty when its cells hold values."""

    record_type = str(rel.get(SOURCE_RECORD_TYPE_KEY) or "").strip()
    if not record_type:
        if rel.get(SOURCE_RECORD_PROJECT_KEY) not in (None, ""):
            raise MappingValidationError(
                f"{label}.{SOURCE_RECORD_PROJECT_KEY} needs {SOURCE_RECORD_TYPE_KEY}: name the "
                "type of the records the column holds ids of."
            )
        return {}
    try:
        record_project_id = source_record_project(rel, project_id)
    except ValueError as exc:
        raise MappingValidationError(f"{label}: {exc}") from exc
    if record_project_id != project_id:
        ensure_target_project_in_tenant(
            session,
            source_project_id=project_id,
            target_project_id=record_project_id,
            label=f"{label}.{SOURCE_RECORD_PROJECT_KEY}",
        )
    with owner_main_scope(record_project_id, session):
        exists = entity_type_exists(
            session, project_id=record_project_id, tenant_id=tenant_id, name=record_type
        )
    if not exists:
        raise MappingValidationError(
            f"{label}.{SOURCE_RECORD_TYPE_KEY}: entity type {record_type!r} does not exist in "
            f"project {record_project_id}."
        )
    keys: dict[str, Any] = {SOURCE_RECORD_TYPE_KEY: record_type}
    if record_project_id != project_id:
        keys[SOURCE_RECORD_PROJECT_KEY] = str(record_project_id)
    return keys


__all__ = ["validated_source_records"]
