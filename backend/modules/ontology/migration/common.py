"""Shared helpers for ontology rename migrations."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition

# Same allowlist used elsewhere in the ontology module. Pin here so every
# rename path validates names before they land in the DB.
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# Cap on the per-type entity walk for property rename. Above this, operators
# should use a backend script with explicit batch handling.
_ENTITY_PROPERTY_RENAME_CAP = 10_000


class EntityCountTooLargeError(ValueError):
    """Raised when the per-type entity count exceeds the in-Python rename cap."""


class InvalidNameError(ValueError):
    """Raised when a new name fails snake_case validation."""


class TypeNotFoundError(LookupError):
    """Raised when the source entity/relationship type can't be resolved."""


class NameCollisionError(ValueError):
    """Raised when the destination name is already taken."""


class PropertyNotFoundError(LookupError):
    """Raised when the source property name doesn't exist on the type."""


@dataclass(frozen=True)
class RenameReport:
    """Counters for downstream rows updated by a rename."""

    entities_updated: int = 0
    relationships_updated: int = 0
    relationship_endpoints_updated: int = 0
    resolution_contracts_updated: int = 0
    project_schemas_updated: int = 0


def _validate_name(label: str, name: str) -> None:
    """Validate names against the ontology snake_case allowlist."""
    if not _NAME_RE.match(name):
        raise InvalidNameError(
            f"{label} {name!r} must match {_NAME_RE.pattern} "
            "(lowercase letters, digits, underscores; first char a letter)"
        )


def _scoped(stmt, tenant_id: Optional[uuid.UUID], column):
    """Apply tenant ownership to a SQLAlchemy statement."""
    if tenant_id is None:
        return stmt.where(col(column).is_(None))
    return stmt.where(col(column) == tenant_id)


def _get_entity_type_or_404(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: Optional[uuid.UUID],
    name: str,
) -> EntityTypeDefinition:
    stmt = select(EntityTypeDefinition).where(col(EntityTypeDefinition.name) == name)
    stmt = _scoped(stmt, tenant_id, EntityTypeDefinition.tenant_id)
    stmt = stmt.where(col(EntityTypeDefinition.project_id) == project_id)
    row = session.scalar(stmt)
    if row is None:
        raise TypeNotFoundError(f"entity type {name!r} not found in this project")
    return row


def _get_relationship_type_or_404(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
    project_id: Optional[uuid.UUID],
    name: str,
) -> RelationshipTypeDefinition:
    stmt = select(RelationshipTypeDefinition).where(col(RelationshipTypeDefinition.name) == name)
    stmt = _scoped(stmt, tenant_id, RelationshipTypeDefinition.tenant_id)
    stmt = stmt.where(col(RelationshipTypeDefinition.project_id) == project_id)
    row = session.scalar(stmt)
    if row is None:
        raise TypeNotFoundError(f"relationship type {name!r} not found in this tenant")
    return row
