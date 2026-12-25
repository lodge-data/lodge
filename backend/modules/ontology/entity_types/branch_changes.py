"""Record the actual entity-type definition in a project branch commit."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.core.ontology.branch_fingerprint import scoped_object_fingerprint
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.modules.project_branches.branches import record_branch_change
from backend.modules.project_branches.copy_on_write import record_working_copy_change


def record_type_created(
    session: Session, row: EntityTypeDefinition, *, actor_id: uuid.UUID | None
) -> None:
    if current_project_branch_id() is None:
        return
    record_branch_change(
        session,
        project_id=row.project_id,
        tenant_id=row.tenant_id,
        resource_kind="entity_type",
        resource_id=row.id,
        display_name=row.display_name,
        details={"name": row.name, "stratum": row.stratum},
        actor_id=actor_id,
        row_fingerprint=scoped_object_fingerprint(row),
    )


def record_type_change(session: Session, row: EntityTypeDefinition) -> None:
    if current_project_branch_id() is None:
        return
    record_working_copy_change(
        session,
        row,
        resource_kind="entity_type",
        display_name=row.display_name,
        change_type="updated",
        details={"name": row.name, "stratum": row.stratum},
        row_fingerprint=scoped_object_fingerprint(row),
    )
