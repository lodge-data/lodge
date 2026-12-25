"""Ontology migration service package."""

import uuid
from typing import Optional

from sqlmodel import Session

from backend.modules.ontology.migration.common import _ENTITY_PROPERTY_RENAME_CAP
from backend.modules.ontology.migration.properties import (
    rename_entity_type_property as _rename_entity_type_property,
)
from backend.modules.ontology.migration.service import (
    EntityCountTooLargeError,
    InvalidNameError,
    NameCollisionError,
    PropertyNotFoundError,
    RenameReport,
    TypeNotFoundError,
    rename_entity_type,
    rename_relationship_type,
)


def rename_entity_type_property(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID,
    type_name: str,
    old_property: str,
    new_property: str,
) -> RenameReport:
    """Rename a property on one entity type and migrate matching entity JSONB keys."""

    return _rename_entity_type_property(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        type_name=type_name,
        old_property=old_property,
        new_property=new_property,
        entity_property_rename_cap=_ENTITY_PROPERTY_RENAME_CAP,
    )

__all__ = [
    "_ENTITY_PROPERTY_RENAME_CAP",
    "EntityCountTooLargeError",
    "InvalidNameError",
    "NameCollisionError",
    "PropertyNotFoundError",
    "RenameReport",
    "TypeNotFoundError",
    "rename_entity_type",
    "rename_entity_type_property",
    "rename_relationship_type",
]
